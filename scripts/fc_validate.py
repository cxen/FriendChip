"""FriendChip hardware-paradigm validation harness (throwaway).

Runs the full default pipeline one stage at a time, each in its correct Pixi env,
and samples per-stage: wall-time, peak process-tree RSS, peak VRAM (nvidia-smi),
min system-available RAM, and the concurrency the paradigm chose (scraped from the
"[parallel] RAM-adaptive …", "gpu_jobs="/"GPU×N" and "cpu_jobs="/"N worker(s)" log
lines). Writes a JSON + text report under <test dir>/_validation/.

Run (from repo root):
  pixi run -e bioio python scripts/fc_validate.py <tier-label>

Stages run on the config already at <test dir>/friendchip_config.json — generate
it first with scripts/fc_make_config.py. optical_flow/growth_of are disabled by default.

Exit status is 1 when a stage failed (the report is still written, and names it),
0 only when every stage returned 0 — so it can gate a chain with ``&&``. It used
to exit 0 after stopping on a failed stage.
"""
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import psutil

REPO = Path(__file__).resolve().parents[1]
TEST_DIR = Path(os.environ["FC_TEST_DIR"]).expanduser()  # the throwaway test experiment dir
CFG = TEST_DIR / "friendchip_config.json"
# FC_PIXI overrides the launcher, so the exit-status contract can be tested
# without running a real stage.
PIXI = os.environ.get("FC_PIXI") or shutil.which("pixi") or "pixi"
label = sys.argv[1] if len(sys.argv) > 1 else "run"

# (stage, env). crop/stab is on-the-fly (no stage). OF/growth_of disabled.
STAGES = [
    ("bio2tiff", "bioio"),
    ("denoising", "bioio"),
    ("segmentation", "omnipose"),
    ("tracking", "tracking"),
    ("accessory_masks", "omnipose"),
    ("lineage", "tracking"),
    ("growth_analysis", "bioio"),
    ("growth_time_analysis", "bioio"),
    ("growth_radius_analysis", "bioio"),
    ("growth_significance", "bioio"),
    ("growth_movies", "bioio"),
    ("growth_radius_movies", "bioio"),
    ("movies", "bioio"),
]

# The runtime logs "[parallel] RAM-adaptive: … → ram_cap=4"; the older wording was
# "effective cap=N". Accept both so the ram_conc column is populated either way.
CONC_RE = re.compile(r"RAM-adaptive:.*?(?:ram_cap|effective cap)=(\d+)")
# The lookbehind keeps a longer key ending in "gpu_jobs=" (max_gpu_jobs=) out.
GPU_RE = re.compile(r"(?<![A-Za-z_])gpu_jobs=(\d+)|GPU×(\d+)|backend=\w+, GPU×(\d+)")
# Tracking's CPU path logs its worker cap as "cpu_jobs=N"; kept apart from
# the GPU column so a CPU run is never read as GPU concurrency. The
# lookbehind keeps a longer key ending in "cpu_jobs=" out. Lineage's and
# segmentation's CPU dispatch lines end "backend=<b>, N worker(s)"; the
# "backend=" anchor keeps out the compute layer's "(N worker(s)) despite a GPU …".
CPU_RE = re.compile(r"(?<![A-Za-z_])cpu_jobs=(\d+)|backend=\w+, (\d+) worker\(s\)")


def gpu_mem_used_mib():
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip().splitlines()
        return max(int(x) for x in out) if out else 0
    except Exception:  # noqa: BLE001 - probe
        return -1


def tree_rss_bytes(proc):
    total = 0
    try:
        procs = [proc] + proc.children(recursive=True)
    except psutil.Error:
        return 0
    for p in procs:
        with contextlib.suppress(psutil.Error):
            total += p.memory_info().rss
    return total


def run_stage(stage, env):
    cmd = [PIXI, "run", "-e", env, "friendchip", stage, "--config", str(CFG)]
    t0 = time.monotonic()
    proc = subprocess.Popen(
        cmd, cwd=str(REPO), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )
    ps = psutil.Process(proc.pid)
    peak_rss = 0
    peak_vram = 0
    min_avail = psutil.virtual_memory().available
    chosen_conc = []
    chosen_gpu = []
    chosen_cpu = []
    stop = threading.Event()

    def sample():
        nonlocal peak_rss, peak_vram, min_avail
        while not stop.is_set():
            peak_rss = max(peak_rss, tree_rss_bytes(ps))
            v = gpu_mem_used_mib()
            if v > 0:
                peak_vram = max(peak_vram, v)
            min_avail = min(min_avail, psutil.virtual_memory().available)
            stop.wait(1.0)  # not sleep: stop.set() must end the sampler at once

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    tail = []
    for line in proc.stdout:
        tail.append(line.rstrip())
        if len(tail) > 40:
            tail.pop(0)
        m = CONC_RE.search(line)
        if m:
            chosen_conc.append(int(m.group(1)))
        g = GPU_RE.search(line)
        if g:
            chosen_gpu.append(int(next(x for x in g.groups() if x)))
        c = CPU_RE.search(line)
        if c:
            chosen_cpu.append(int(next(x for x in c.groups() if x)))
        print(f"  [{stage}] {line.rstrip()}")
    rc = proc.wait()
    stop.set()
    sampler.join(timeout=3)
    return {
        "stage": stage, "env": env, "rc": rc,
        "wall_s": round(time.monotonic() - t0, 1),
        "peak_rss_gib": round(peak_rss / 2**30, 2),
        "peak_vram_mib": peak_vram,
        "min_avail_ram_gib": round(min_avail / 2**30, 2),
        "ram_concurrency": chosen_conc,
        "gpu_concurrency": chosen_gpu,
        "cpu_concurrency": chosen_cpu,
        "tail": tail[-8:] if rc != 0 else [],
    }


def main():
    out_dir = TEST_DIR / "_validation"
    out_dir.mkdir(exist_ok=True)
    started = datetime.now(UTC).isoformat()
    results = []
    print(f"=== FriendChip validation [{label}] @ {started} ===")
    for stage, env in STAGES:
        print(f"\n--- {stage} ({env}) ---")
        r = run_stage(stage, env)
        results.append(r)
        print(f"  → rc={r['rc']} wall={r['wall_s']}s peak_rss={r['peak_rss_gib']}GiB "
              f"peak_vram={r['peak_vram_mib']}MiB ram_conc={r['ram_concurrency']} "
              f"gpu_conc={r['gpu_concurrency']} cpu_conc={r['cpu_concurrency']}")
        report = {"label": label, "started": started, "stages": results}
        (out_dir / f"report_{label}.json").write_text(json.dumps(report, indent=2))
        if r["rc"] != 0:
            print(f"  !! {stage} FAILED (rc={r['rc']}); tail:")
            for ln in r["tail"]:
                print(f"     {ln}")
            print("  Stopping pipeline.")
            break
    # text summary
    lines = [f"FriendChip validation [{label}]  started {started}", ""]
    lines.append(f"{'stage':<24}{'rc':>3}{'wall_s':>9}{'rss_GiB':>9}"
                 f"{'vram_MiB':>10}{'ram_conc':>12}{'gpu_conc':>10}{'cpu_conc':>10}")
    for r in results:
        lines.append(f"{r['stage']:<24}{r['rc']:>3}{r['wall_s']:>9}"
                     f"{r['peak_rss_gib']:>9}{r['peak_vram_mib']:>10}"
                     f"{str(max(r['ram_concurrency']) if r['ram_concurrency'] else '-'):>12}"
                     f"{str(max(r['gpu_concurrency']) if r['gpu_concurrency'] else '-'):>10}"
                     f"{str(max(r['cpu_concurrency']) if r['cpu_concurrency'] else '-'):>10}")
    (out_dir / f"summary_{label}.txt").write_text("\n".join(lines))
    print("\n" + "\n".join(lines))
    print(f"\nReport: {out_dir}/report_{label}.json")
    failed = [r["stage"] for r in results if r["rc"] != 0]
    if failed:
        print(f"FAILED: {', '.join(failed)} — later stages were not run.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
