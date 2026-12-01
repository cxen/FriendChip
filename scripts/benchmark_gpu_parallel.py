"""Benchmark a GPU stage's worker×core split to find the best concurrency.

Covers `--stage segmentation` and `--stage tracking` — both are sized by
`_plan_gpu_execution`, so the same sweep applies to either.

Why this exists
---------------
Segmentation's GPU path auto-sizes to ``min(VRAM, cores, RAM)`` and splits the CPU
cores evenly across workers (``_cpu_pack``: N workers × ``cores // N`` threads each).
Now that the numba + parlay layers are actually pinned ([INV-17]), the open question
is *which split wins* — 1 worker on all cores, or 4 workers on a quarter each. The
GPU does the network forward pass; the CPU does the (numba) flow-following and
(parlay) DBSCAN, and the two channels differ (Phase is CPU-heavier than the fluor
channels). That balance is empirical, so measure it.

For each requested ``max_gpu_jobs`` value this runs the *real* segmentation CLI on a
small position subset and records wall time, the concurrency the runner actually
chose, peak VRAM, peak system load, and peak host-RAM use.

Safety
------
This NEVER touches the source experiment. It builds an **isolated throwaway
workdir**: the requested positions' TIFFs are *referenced* in (read-only — symlink,
else hardlink, else copy; CIFS supports no symlinks), a copy of
the config is rewritten to point ``source_directory`` at the workdir (and, for
segmentation, ``paths.tiff_directory`` at the TIFFs staged as ``Tiff`` inside it,
wherever the real ones live), and all output masks land inside the workdir. Delete ``--workdir`` when done. Do not point
``--workdir`` at a real experiment directory.

Run it in a *quiet window* — it saturates the GPU and CPU by design, so don't run it
while other users share the box (that's the very contention we just fixed).

Example
-------
    pixi run -e bioio python scripts/benchmark_gpu_parallel.py \
        --source-config "/path/to/experiment/friendchip_config.json" \
        --workdir /tmp/seg_bench \
        --positions Pos01,Pos02,Pos03,Pos04 \
        --max-gpu-jobs 1,2,3,4 \
        --frames 60

The driver is pure-stdlib and env-agnostic; it shells out to
``pixi run -e omnipose friendchip segmentation`` for each split. Must be run from a
checkout that contains the thread-pinning fix (so the omnipose env imports it).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

# The TIFF root has no fixed name: `paths.tiff_directory` locates it, relative to
# the experiment or absolute. This driver imports no FriendChip, so
# `_tiff_root_of` is a stdlib copy of the `_tiff_root` helper and this its default.
_DEFAULT_TIFF_DIR = "Tiff"  # tiff-root-exempt: the stdlib copy's default
# The input_dir value standing for that root (never a real directory name).
TIFF_ROOT = "<paths.tiff_directory>"

# Per-stage: the pixi env, the input directory to symlink in, the output dir to
# clear between runs, and the log line proving the run finished. Both stages are
# GPU stages sized by _plan_gpu_execution, so the same sweep applies.
_STAGES: dict[str, dict[str, str]] = {
    "segmentation": {
        "env": "omnipose",
        "input_dir": TIFF_ROOT,
        "output_dir": "Segmentation_masks",
        "done_marker": "Segmentation complete:",
    },
    "tracking": {
        "env": "tracking",
        "input_dir": "Segmentation_masks",
        "output_dir": "Tracking",
        "done_marker": "Tracking complete",
    },
}


def _link_or_copy(src: Path, dst: Path) -> None:
    """Reference `src` at `dst` as cheaply as the filesystem allows.

    A symlink is the cheapest and is what a local workdir gets. **CIFS does not
    support them** — `OSError: [Errno 95] Operation not supported` — and a share
    is exactly where this project's experiments live, so a benchmark that only
    symlinks cannot measure the I/O path that matters. Hardlinks DO work on the
    mount (tested), and cost nothing; a copy is the last resort for a filesystem
    that allows neither, or for a cross-device link.

    Every mode is read-only with respect to the source: a hardlink shares the
    inode, so the workdir must never write to these paths — it does not, it only
    reads TIFFs and writes masks into its own output directory.
    """
    try:
        dst.symlink_to(src.resolve())
        return
    except OSError:
        pass
    try:
        os.link(src, dst)
        return
    except OSError:
        pass
    shutil.copy2(src, dst)


def _tiff_root_of(cfg: dict, src_dir: Path) -> Path:
    """The experiment's TIFF root, as FriendChip's `_tiff_root` resolves it."""
    raw = (cfg.get("paths") or {}).get("tiff_directory") or _DEFAULT_TIFF_DIR
    p = Path(str(raw)).expanduser()
    return p if p.is_absolute() else src_dir / p


# Written into every workdir this script creates. `_run_one` deletes stage output
# under the workdir, so it refuses any directory that does not carry this mark.
WORKDIR_MARKER = ".friendchip_benchmark_workdir"


def _check_workdir(
    workdir: Path, src_dir: Path, source_config: Path, *inputs: Path
) -> Path:
    """Refuse a workdir that is, or contains, the real experiment.

    The workdir's config is rewritten and its stage output deleted per run, so
    `--workdir` equal to the experiment (or a symlink alias of it) overwrote the
    real config and removed Segmentation_masks/Tracking. A pre-existing
    directory is accepted only if this script created it. ``inputs`` are real
    input trees that may lie outside the experiment (an absolute TIFF root),
    refused the same way.
    """
    resolved = workdir.resolve()
    protected = {src_dir.resolve(), source_config.resolve().parent}
    protected |= {p.resolve() for p in inputs}
    for real in protected:
        if resolved == real or real.is_relative_to(resolved):
            raise SystemExit(
                f"refusing --workdir {workdir}: it is or contains the real "
                f"experiment {real}. Pass a fresh scratch directory."
            )
    if resolved.exists():
        if not resolved.is_dir():
            raise SystemExit(f"refusing --workdir {workdir}: not a directory")
        if any(resolved.iterdir()) and not (resolved / WORKDIR_MARKER).is_file():
            raise SystemExit(
                f"refusing --workdir {workdir}: it already holds files and was not "
                "created by this benchmark. Pass a fresh scratch directory."
            )
    return resolved


def _build_workdir(
    source_config: Path,
    workdir: Path,
    positions: list[str],
    frames: int | None,
    input_dirname: str = TIFF_ROOT,
) -> Path:
    """Create an isolated workdir: symlinked TIFFs + a rewritten config. Returns
    the path to the workdir config the CLI should be pointed at."""
    cfg = json.loads(source_config.read_text())
    # Mirror friendchip.config.adapters.source_directory: paths.source_directory
    # takes precedence, then experiment.source_directory.
    paths = cfg.get("paths") or {}
    experiment = cfg.get("experiment") or {}
    raw_src = paths.get("source_directory") or experiment.get("source_directory")
    if not raw_src:
        raise SystemExit(
            "source_directory not found in config (paths/experiment.source_directory)"
        )
    # A relative value names a directory relative to the config FILE, as
    # friendchip.config.store.anchor_path reads it, never the cwd.
    src_dir = Path(raw_src).expanduser()
    if not src_dir.is_absolute():
        src_dir = (source_config.expanduser().absolute().parent / src_dir).resolve()
    # The TIFF root is staged at the default name inside the workdir, and the
    # workdir config says so: joining an absolute paths.tiff_directory onto the
    # workdir gave the real tree back, which the rebuild below then
    # removed.
    if input_dirname == TIFF_ROOT:
        src_tiff = _tiff_root_of(cfg, src_dir)
        tiff_name = _DEFAULT_TIFF_DIR
    else:
        src_tiff = src_dir / input_dirname
        tiff_name = input_dirname

    workdir = _check_workdir(workdir, src_dir, source_config, src_tiff)
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / WORKDIR_MARKER).write_text(str(source_config.resolve()) + "\n")
    dst_tiff = workdir / tiff_name
    # Rebuilt from nothing on every preparation. Overlaying the new selection on a
    # reused workdir kept every surplus frame of a larger earlier run, and kept a
    # previous SOURCE's links wherever the filenames matched — so the timings
    # measured a different workload from the one the result JSON
    # described.
    # The tree holds only links/copies this script made, inside a
    # workdir `_check_workdir` has confirmed is ours; rmtree removes links, never
    # their targets, and refuses outright if the tree itself is a symlink.
    if dst_tiff.is_symlink():
        raise SystemExit(f"refusing to rebuild {dst_tiff}: it is a symlink")
    if dst_tiff.exists():
        shutil.rmtree(dst_tiff)
    for pos in positions:
        # chamber-source-exempt: a validation script over acquired positions
        src_pos = src_tiff / pos
        if not src_pos.is_dir():
            raise SystemExit(f"position TIFFs not found: {src_pos}")
        for ch_dir in sorted(p for p in src_pos.iterdir() if p.is_dir()):
            # chamber-source-exempt: a validation script over acquired positions
            dst_ch = dst_tiff / pos / ch_dir.name
            dst_ch.mkdir(parents=True, exist_ok=True)
            tiffs = sorted(ch_dir.glob("*.tif")) + sorted(ch_dir.glob("*.tiff"))
            if frames:
                tiffs = tiffs[:frames]
            for f in tiffs:
                _link_or_copy(f, dst_ch / f.name)

    # Rewrite config: isolate to workdir, limit to the subset. Keep every other
    # section (crop rects, channels, denoising) so the work matches the real run.
    # Write both keys the adapter reads so the runner resolves the workdir.
    cfg.setdefault("paths", {})["source_directory"] = str(workdir)
    if input_dirname == TIFF_ROOT:
        cfg["paths"]["tiff_directory"] = tiff_name
    cfg.setdefault("experiment", {})["source_directory"] = str(workdir)
    cfg.setdefault("positions", {})["selected"] = positions
    cfg.setdefault("compute", {})["backend"] = "native"
    out_cfg = workdir / "friendchip_config.json"
    out_cfg.write_text(json.dumps(cfg, indent=2))
    return out_cfg


class _Sampler:
    """Polls GPU VRAM, system load, and host-RAM use; tracks peaks."""

    def __init__(self, interval: float = 2.0) -> None:
        self.interval = interval
        self.peak_vram_mib = 0
        self.peak_load1 = 0.0
        self.peak_ram_used_gib = 0.0
        # Per-WORKER resident memory — the quantity RAM admission actually uses.
        # Recorded because inferring it from system totals is what produced a
        # wrong answer in the opposite direction on 2026-08-11: subtracting
        # `MemAvailable` measures the MARGINAL cost of one more worker and so
        # misses the fixed baseline every worker carries, which is most of a short
        # job's footprint. Sample the process, not the box.
        self.peak_worker_rss_gib = 0.0
        self.peak_driver_rss_gib = 0.0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                out = subprocess.run(
                    ["nvidia-smi", "--query-gpu=memory.used",
                     "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=5,
                )
                if out.returncode == 0 and out.stdout.strip():
                    self.peak_vram_mib = max(
                        self.peak_vram_mib,
                        max(int(x) for x in out.stdout.split()),
                    )
            except Exception:  # noqa: BLE001 - probe
                pass
            with contextlib.suppress(Exception):
                self.peak_load1 = max(self.peak_load1, os.getloadavg()[0])
            try:
                mem = dict(
                    line.split(":")[0:2] for line in
                    Path("/proc/meminfo").read_text().splitlines() if ":" in line
                )
                total = int(mem["MemTotal"].split()[0])
                avail = int(mem["MemAvailable"].split()[0])
                self.peak_ram_used_gib = max(
                    self.peak_ram_used_gib, (total - avail) / 2**20
                )
            except Exception:  # noqa: BLE001 - probe
                pass
            self._sample_rss()
            self._stop.wait(self.interval)

    def _sample_rss(self) -> None:
        """Peak RSS of the largest worker, and of the driver — separately.

        The two are NOT interchangeable: `growth_radius_analysis` peaks at 8.0 GiB
        on the DRIVER against 1.87 GiB in its largest worker, and a driver-side
        memory problem presents as N dead workers, which is misdirection.

        Workers are found by PARENTAGE, not by name. This used to match the ``ray::``
        proctitle, which Ray rewrote onto each worker; the ``native`` backend's
        workers are plain spawned interpreters whose command line names no function,
        so a name match silently reported 0.00 GiB for every worker — a benchmark
        column that is always zero reads as "workers are cheap", which is the exact
        opposite of what it would be measuring.
        """
        try:
            out = subprocess.run(
                ["ps", "-eo", "pid=,ppid=,rss=,args="],
                capture_output=True, text=True, timeout=5,
            )
        except Exception:  # noqa: BLE001 - probe
            return
        if out.returncode != 0:
            return
        rows = []
        for line in out.stdout.splitlines():
            parts = line.strip().split(None, 3)
            if len(parts) < 4 or not (parts[0].isdigit() and parts[1].isdigit()):
                continue
            rows.append((int(parts[0]), int(parts[1]), int(parts[2]), parts[3]))

        drivers = {
            pid for pid, _ppid, _rss, args in rows
            if " friendchip " in f" {args} " or "/friendchip " in args
        }
        for pid, ppid, rss, args in rows:
            gib = rss / 2**20
            if pid in drivers:
                self.peak_driver_rss_gib = max(self.peak_driver_rss_gib, gib)
            elif ppid in drivers and "multiprocessing" in args:
                self.peak_worker_rss_gib = max(self.peak_worker_rss_gib, gib)

    def __enter__(self) -> _Sampler:
        self._t.start()
        return self

    def __exit__(self, *a: object) -> None:
        self._stop.set()
        self._t.join(timeout=self.interval + 1)


def _run_one(
    config: Path, max_gpu_jobs: int, manifest: Path | None, stage: str = "segmentation"
) -> dict:
    """Run one stage once at the given concurrency; return measured metrics."""
    spec = _STAGES[stage]
    if not (config.parent / WORKDIR_MARKER).is_file():
        raise SystemExit(
            f"refusing to benchmark in {config.parent}: no {WORKDIR_MARKER}, so it "
            "is not a workdir this script built (its output would be deleted)"
        )
    cfg = json.loads(config.read_text())
    cfg.setdefault("compute", {})["max_gpu_jobs"] = max_gpu_jobs
    config.write_text(json.dumps(cfg, indent=2))

    # Fresh output each run so every split does the full work. Tracking also
    # keeps per-split checkpoints under its output root, which would otherwise
    # make every run after the first a no-op skip.
    out = config.parent / spec["output_dir"]
    if out.exists():
        shutil.rmtree(out)

    cmd = ["pixi", "run"]
    if manifest:
        cmd += ["--manifest-path", str(manifest)]
    cmd += ["-e", spec["env"], "friendchip", stage, "--config", str(config)]

    with _Sampler() as s:
        t0 = time.monotonic()
        proc = subprocess.run(cmd, capture_output=True, text=True)
        wall = time.monotonic() - t0

    log = proc.stdout + proc.stderr
    # segmentation logs "GPU×N"; tracking logs "gpu_jobs=N".
    chosen = next(
        (ln.split("GPU×")[1].split()[0] for ln in log.splitlines() if "GPU×" in ln),
        next(
            (ln.split("gpu_jobs=")[1].split()[0].rstrip(",")
             for ln in log.splitlines() if "gpu_jobs=" in ln),
            "?",
        ),
    )
    ok = spec["done_marker"] in log and proc.returncode == 0
    return {
        "stage": stage,
        "max_gpu_jobs": max_gpu_jobs,
        "cores_per_worker": (os.cpu_count() or 0) // max(1, max_gpu_jobs),
        "chosen_gpu_conc": chosen,
        "wall_s": round(wall, 1),
        "peak_vram_mib": s.peak_vram_mib,
        "peak_load1": round(s.peak_load1, 1),
        "peak_ram_used_gib": round(s.peak_ram_used_gib, 1),
        "peak_worker_rss_gib": round(s.peak_worker_rss_gib, 2),
        "peak_driver_rss_gib": round(s.peak_driver_rss_gib, 2),
        "ok": ok,
        "returncode": proc.returncode,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source-config", required=True, type=Path,
                    help="Real experiment config (read-only; TIFFs are symlinked).")
    ap.add_argument("--workdir", required=True, type=Path,
                    help="Throwaway isolated dir (created). Delete when done.")
    ap.add_argument("--positions", required=True,
                    help="Comma list, e.g. Pos01,Pos02,Pos03,Pos04")
    ap.add_argument("--max-gpu-jobs", default="1,2,3,4",
                    help="Comma list of concurrency levels to compare.")
    ap.add_argument("--frames", type=int, default=None,
                    help="Limit to first N frames/channel (faster). Omit = all.")
    ap.add_argument("--manifest-path", type=Path, default=None,
                    help="pixi.toml path (default: pixi auto-detects from cwd).")
    ap.add_argument("--stage", default="segmentation", choices=sorted(_STAGES),
                    help="which GPU stage to sweep (default segmentation)")
    ap.add_argument("--out", type=Path, default=None,
                    help="Results JSON (default: <workdir>/seg_parallel_benchmark.json)")
    args = ap.parse_args()

    positions = [p.strip() for p in args.positions.split(",") if p.strip()]
    splits = [int(x) for x in args.max_gpu_jobs.split(",") if x.strip()]
    out = args.out or (args.workdir / f"{args.stage}_parallel_benchmark.json")

    config = _build_workdir(
        args.source_config, args.workdir, positions, args.frames,
        input_dirname=_STAGES[args.stage]["input_dir"],
    )
    print(f"Isolated workdir: {args.workdir}  stage: {args.stage}")
    print(f"Positions: {positions}  frames/ch: {args.frames or 'all'}  "
          f"cores: {os.cpu_count()}\n")

    results = []
    for s in splits:
        print(f"--- max_gpu_jobs={s} (target {(os.cpu_count() or 0)//max(1, s)} "
              f"cores/worker) ...")
        r = _run_one(config, s, args.manifest_path, stage=args.stage)
        results.append(r)
        print(f"    chosen GPU×{r['chosen_gpu_conc']}  wall={r['wall_s']}s  "
              f"VRAM={r['peak_vram_mib']}MiB  load={r['peak_load1']}  "
              f"RAM={r['peak_ram_used_gib']}GiB  "
              f"worker_rss={r['peak_worker_rss_gib']}GiB  "
              f"driver_rss={r['peak_driver_rss_gib']}GiB  ok={r['ok']}")

    out.write_text(json.dumps({"stage": args.stage,
                               "positions": positions, "frames": args.frames,
                               "cores": os.cpu_count(), "results": results}, indent=2))
    print(f"\nResults → {out}")
    print(f"{'max_gpu_jobs':>12} {'cores/wkr':>10} {'GPU×':>6} {'wall_s':>9} "
          f"{'VRAM_MiB':>9} {'load1':>7} {'RAM_GiB':>8} {'wkrRSS':>8} {'drvRSS':>8}")
    for r in results:
        print(f"{r['max_gpu_jobs']:>12} {r['cores_per_worker']:>10} "
              f"{r['chosen_gpu_conc']:>6} {r['wall_s']:>9} {r['peak_vram_mib']:>9} "
              f"{r['peak_load1']:>7} {r['peak_ram_used_gib']:>8} "
              f"{r['peak_worker_rss_gib']:>8} {r['peak_driver_rss_gib']:>8}")
    best = min((r for r in results if r["ok"]), key=lambda r: r["wall_s"], default=None)
    if best:
        print(f"\nFastest: max_gpu_jobs={best['max_gpu_jobs']} "
              f"({best['wall_s']}s, GPU×{best['chosen_gpu_conc']}). "
              f"Set compute.max_gpu_jobs accordingly.")


if __name__ == "__main__":
    main()
