"""Generate a FriendChip validation config from the known-good old config.

Same experiment, renamed/relocated — so ROIs, groups, splits transfer. We only
patch paths + reference_file, add a `compute` section (max_gpu_jobs=4 to exercise
GPU auto-sizing on the 12 GB card), and for the subset tier narrow positions +
frame range. Saves to <test dir>/friendchip_config.json (INV-02 compliant) and
prints the resolved scope for review BEFORE any heavy run.

Usage: python scripts/fc_make_config.py {tier1|tier2}

This is NOT the public demo. It sizes the hardware-validation tiers on a private
20-position experiment: the one ``.nd2`` in ``$FC_TEST_DIR`` (or the file named by
``$FC_TEST_ND2``), beside that experiment's own config as
``friendchip_config_old.json``, whose four groups it reads in position order. The
public demo (``examples/Example_Coculture_FriendChip.nd2``: one position, 27 frames)
ships its complete config as ``examples/friendchip_config.json`` and needs no
generator (see ``examples/README.md``).

The tier is parsed before anything is read or written: any other value used to
fall through to the FULL tier2 workload and overwrite the saved config with it, so a typo such as ``teir1`` quietly widened the run.
"""
import argparse
import copy
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from friendchip.config.store import save_config
from friendchip.runners._helpers import (
    _resolve_frame_range_for_position,
    _resolve_positions,
    _resolve_split_ranges,
    _section,
)

_ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
_ap.add_argument("tier", nargs="?", default="tier1", choices=("tier1", "tier2"),
                 help="tier1: 6 positions x frames 200-300; tier2: 20 x 200-600")
tier = _ap.parse_args().tier

TEST_DIR = Path(os.environ["FC_TEST_DIR"]).expanduser()  # the throwaway test experiment dir
# The private 20-position copy, not the public demo. Its file name is never spelled
# here: $FC_TEST_ND2 names it, else it is the one .nd2 in the test dir.
if os.environ.get("FC_TEST_ND2"):
    ND2 = Path(os.environ["FC_TEST_ND2"]).name
else:
    _nd2s = sorted(p.name for p in TEST_DIR.glob("*.nd2"))
    if len(_nd2s) != 1:
        sys.exit(f"Expected exactly one .nd2 in {TEST_DIR}, found {len(_nd2s)}; "
                 "set FC_TEST_ND2 to choose one.")
    ND2 = _nd2s[0]

old = json.loads((TEST_DIR / "friendchip_config_old.json").read_text())
cfg = copy.deepcopy(old)

# --- path fixes (same experiment, new location/name) ---
cfg["experiment"]["source_directory"] = str(TEST_DIR)
cfg["paths"]["source_directory"] = str(TEST_DIR)
cfg["bio2tiff"]["reference_file"] = ND2

# --- compute section: exercise GPU auto-sizing (ceiling 4 > default 2) ---
cfg["compute"] = {
    "backend": "native",
    "max_gpu_jobs": 4,
    "gpu_mem_per_job_mb": 0,      # 0 → runner built-in estimate
    "gpu_mem_headroom": 0.15,
    "ram_headroom_frac": 0.40,
    "max_retries": 1,
    "retry_backoff_s": 5,
}

sel = cfg["positions"]["mark_and_find_groups_selection"]
# The experiment's own groups (Mark-and-Find scenes), in position order: the
# group names are read from its config, never spelled here.
groups = sorted(sel, key=lambda g: sel[g]["position_range"][0])

if tier == "tier1":
    # 6 positions (Pos01-06), frames 200-300: the first group's five (1-5) and
    # the first position of the second (6).
    first, second = groups[:2]
    cfg["positions"]["selected"] = [f"Pos{n:02d}" for n in range(1, 7)]
    cfg["bio2tiff"]["selected_groups"] = [first, second]
    cfg["acquisition"] = cfg.get("acquisition", {})
    sel[first]["position_range"] = [1, 5]
    sel[first]["frame_range"] = [200, 300]
    sel[second]["position_range"] = [6, 6]
    sel[second]["frame_range"] = [200, 300]
    # bio2tiff iterates EVERY group in mark_and_find_groups_selection (it does NOT
    # honour bio2tiff.selected_groups), so prune to the two tier1 groups — otherwise
    # the other two (10 positions × frames 200-600) would also be exported.
    sel = {g: m for g, m in sel.items() if g in cfg["bio2tiff"]["selected_groups"]}
    cfg["positions"]["mark_and_find_groups_selection"] = sel
    cfg["splits"] = {
        "selected": ["sub"],
        "split_ranges": [{"name": "sub", "range": [200, 300], "start_frame": 200}],
    }
elif tier == "tier2":  # full usual analysis: Pos1-20, frames 200-600
    cfg["positions"]["selected"] = [f"Pos{n:02d}" for n in range(1, 21)]
    cfg["bio2tiff"]["selected_groups"] = list(groups)
    for g in sel.values():
        g["frame_range"] = [200, 600]
    cfg["splits"] = {
        "selected": ["full"],
        "split_ranges": [{"name": "full", "range": [200, 600], "start_frame": 200}],
    }
else:  # unreachable: argparse restricts the choices
    raise SystemExit(f"unknown tier {tier!r}")

# --- save (INV-02: must land at <source_directory>/friendchip_config.json) ---
out = TEST_DIR / "friendchip_config.json"
save_config(out, cfg)

# --- print resolved scope for review ---
positions = _resolve_positions(cfg)
splits = _resolve_split_ranges(cfg)
compute = _section(cfg, "compute")
print(f"\n=== {tier} → {out} ===")
print(f"positions ({len(positions)}): {positions}")
print(f"selected_groups: {cfg['bio2tiff']['selected_groups']}")
for g, m in sel.items():
    if g in cfg["bio2tiff"]["selected_groups"]:
        print(f"  {g}: pos_range={m['position_range']} frame_range={m['frame_range']}")
print(f"frame_range(Pos01): {_resolve_frame_range_for_position(cfg, 'Pos01')}")
print(f"splits: {splits}")
print(f"compute: max_gpu_jobs={compute['max_gpu_jobs']} backend={compute['backend']} "
      f"ram_headroom={compute['ram_headroom_frac']}")
print(f"derive_gfp_from_phase: {cfg['segmentation']['derive_gfp_from_phase']}")
print(f"denoising.channels: {cfg['denoising']['channels']} (empty = denoise noop)")
print(f"crop rects present: {len(cfg['crop_stabilisation']['positions'])} positions")
