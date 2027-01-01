#!/usr/bin/env python
"""Import-check a Pixi environment's scientific stack.

``pixi list`` reports what the *lock* says is installed. It does not open the
packages. Both are needed, because an environment can satisfy its lock and still
be unusable:

* ``cv2`` kept its 74 MB ``cv2.abi3.so`` but lost ``__init__.py``, so Python
  treated the directory as an empty namespace package — ``import cv2`` succeeded
  and every attribute was missing.
* ``numba`` and ``llvmlite`` vanished from ``site-packages`` entirely while
  ``pixi list`` still reported 0.66.0 / 0.48.0.

Neither was visible to ``pixi list``, ``pixi install`` (which considers a package
present if its metadata is), or a lock diff. Both took down segmentation — the
numba one *silently*, because the worker processes' logs did not reach the console
at the time, so every position reported "done" having written nothing.

Run this after any change to ``pixi.toml`` / ``pixi.lock``, after a
``pixi install``, and before a long unattended run. It costs seconds.

    pixi run -e omnipose verify-env
    pixi run -e tracking verify-env

Exit code is non-zero if anything fails to import, so it can gate a pipeline.
"""
from __future__ import annotations

import argparse
import importlib
import sys

# The modules each environment exists to provide. Deliberately the *scientific*
# stack, not FriendChip itself — a broken friendchip import is loud, these are not.
# psutil is in EVERY list on purpose: it is the only import the shared sizing layer
# (_helpers/allocation.py, compute.py) needs in all three envs, and its absence is
# SILENT — _host_available_bytes returns None and [INV-18]'s RAM admission degrades
# to "allow the ceiling" with nothing logged (measured 2026-08-22).
STACKS: dict[str, list[str]] = {
    "bioio": [
        "numpy", "pandas", "scipy", "skimage", "tifffile", "h5py",
        "cv2", "matplotlib", "statsmodels", "seaborn", "psutil",
        # The compiled disc counts: lost, the slower numpy path runs silently.
        "numba", "llvmlite",
        # growth-database's warehouse (it was checked only under the
        # retired notebook env, so no env that ships it imported it).
        "duckdb",
        # The notebook templates' dataframe library, which pixi.toml declares for
        # bioio so the suite executes their statistic; lost, those
        # tests would fail mid-run.
        "polars",
    ],
    "omnipose": [
        # numba/llvmlite are the mask-reconstruction path and come from the PyPI
        # omnipose/cellpose chain — the exact pair that went missing.
        "numba", "llvmlite", "cv2", "torch", "skimage", "tifffile",
        "omnipose", "cellpose_omni", "psutil",
    ],
    # numpy first, as the stages do: on an old Linux (Debian 10) torch loads the system's
    # libstdc++, and numpy's then fails to load after it.
    "tracking": ["numpy", "torch", "scipy", "h5py", "pandas", "skimage", "psutil"],
}

# cupy is DECLARED for these envs on linux-64 (pixi.toml), so there its absence is
# a corrupted env, not an optional one. Elsewhere (macOS) it is legitimately absent
# and the compute probe is simply skipped. Every import error used to be swallowed
# as "no cupy", so a deleted cupy printed "all good" — and skipped the
# kernel probe below, which exists to catch the neighbouring failure.
CUPY_REQUIRED: dict[str, set[str]] = {"bioio": {"linux-64"}, "tracking": {"linux-64"}}


def current_platform() -> str:
    """The pixi platform name for this interpreter (only the ones the lock carries)."""
    import platform

    machine = platform.machine().lower()
    if sys.platform.startswith("linux"):
        return "linux-aarch64" if machine in ("aarch64", "arm64") else "linux-64"
    if sys.platform == "darwin":
        return "osx-arm64" if machine == "arm64" else "osx-64"
    return sys.platform


# Environments whose whole purpose is GPU work: a CPU-only fallback here is a
# silent 10x slowdown, so report it rather than let it pass unnoticed.
GPU_ENVS = {"omnipose", "tracking"}


def check(env: str, *, require_gpu: bool, platform: str | None = None) -> int:
    modules = STACKS.get(env)
    if modules is None:
        print(f"No module list for environment {env!r}; known: {sorted(STACKS)}")
        return 2

    failures: list[tuple[str, str]] = []
    print(f"verifying {env} ({len(modules)} modules)")
    for name in modules:
        try:
            mod = importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 - reporting every failure is the point
            failures.append((name, f"{type(exc).__name__}: {exc}"))
            print(f"  FAIL {name:16s} {type(exc).__name__}: {exc}")
            continue
        version = getattr(mod, "__version__", "")
        # A namespace package imports fine and is useless — the cv2 failure mode.
        if getattr(mod, "__file__", None) is None:
            failures.append((name, "namespace package (no __file__) — files missing"))
            print(f"  FAIL {name:16s} namespace package, no __file__ — files missing")
            continue
        print(f"  ok   {name:16s} {version}")

    platform = platform or current_platform()
    cupy_required = platform in CUPY_REQUIRED.get(env, set())
    try:
        importlib.import_module("cupy")
        has_cupy = True
    except Exception as exc:  # noqa: BLE001 - probe; required-ness decides below
        has_cupy = False
        if cupy_required:
            failures.append(("cupy", f"{type(exc).__name__}: {exc}"))
            print(f"  FAIL {'cupy':16s} {type(exc).__name__}: {str(exc)[:80]}")
    if has_cupy:
        # cupy answers `mem_info` (a driver call) even when it cannot run a
        # kernel: an env with cupy but without the CUDA runtime wheels.
        # Prove it can.
        try:
            cp = importlib.import_module("cupy")
            cufft = importlib.import_module("cupyx.scipy.fft")
            x = cp.arange(8, dtype=cp.float32) + 1.0
            cufft.rfft(x)
            if float(x.sum()) == 36.0:
                print(f"  ok   {'cupy-compute':16s} kernel + cuFFT ran on the device")
            else:
                print(f"  FAIL {'cupy-compute':16s} kernel returned the wrong sum")
                failures.append(("cupy-compute", "kernel returned the wrong sum"))
        except Exception as exc:  # noqa: BLE001 - probe
            print(f"  FAIL {'cupy-compute':16s} {type(exc).__name__}: {str(exc)[:80]}")
            failures.append(("cupy-compute", f"{type(exc).__name__}: {exc}"))

    if env in GPU_ENVS and not failures:
        try:
            torch = importlib.import_module("torch")
            if torch.cuda.is_available():
                print(f"  ok   {'cuda':16s} {torch.cuda.get_device_name(0)}")
            else:
                print("  WARN cuda             not available — this env will run on CPU")
                if require_gpu:
                    failures.append(("cuda", "not available"))
        except Exception as exc:  # noqa: BLE001 - diagnostic
            # A probe that RAISED has not shown a GPU. Under --require-gpu that is
            # a failure, not a warning — it used to print "all good".
            if require_gpu:
                print(f"  FAIL cuda             probe failed: {exc}")
                failures.append(("cuda", f"probe failed: {type(exc).__name__}: {exc}"))
            else:
                print(f"  WARN cuda             probe failed: {exc}")

    if failures:
        print(f"\n{len(failures)} problem(s) in {env}. The environment is not usable.")
        print("Metadata can disagree with what is on disk, and `pixi install` will")
        print("not notice. Rebuild it:")
        print(f"    rm -rf .pixi/envs/{env} && pixi install -e {env}")
        return 1
    print(f"\n{env}: all good")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("env", nargs="?", help="environment name (default: autodetect)")
    ap.add_argument("--require-gpu", action="store_true",
                    help="fail, not warn, when a GPU env has no CUDA")
    args = ap.parse_args()

    env = args.env
    if not env:
        # Pixi exposes the active environment; fall back to the interpreter path.
        import os
        env = os.environ.get("PIXI_ENVIRONMENT_NAME") or ""
        if not env:
            for candidate in STACKS:
                if f"/envs/{candidate}/" in sys.executable:
                    env = candidate
                    break
    if not env:
        print("Could not determine the environment; pass it explicitly.")
        return 2
    return check(env, require_gpu=args.require_gpu)


if __name__ == "__main__":
    raise SystemExit(main())
