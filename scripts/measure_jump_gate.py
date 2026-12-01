#!/usr/bin/env python
"""Measure what the area-jump gate costs, per position / channel / split. READ-ONLY.

Why a script
------------
``growth_analysis`` writes a ``*_jump_gate.json`` sidecar beside every output and logs a
one-line summary — but only since 2026-08-02. Every experiment processed before that has
neither, and its logs carry no "Jump gate" line at all, so the obvious question about any
given run ("is this loss rate normal, or is it high for this dataset?") cannot be answered
against the experiments that would answer it without re-running the stage for hours.

This recomputes the gate from ``track_output_strack.csv`` — the same PRE-gate table the runner
reads — so any experiment with a lineage tree can be measured in minutes. It writes nothing
into the experiment (an ``--out`` inside it is refused); everything goes to ``--out``.

What it reports, and why each column
------------------------------------
``steps_over_gate_pct`` is the length-independent number: the fraction of frame-to-frame steps
whose |Δ ln area| exceeds the gate. Prefer it for comparison.

``discarded_whole_pct`` is NOT comparable across splits of different length. A track is
discarded only when no surviving segment is long enough to fit a growth window, so a short
split discards more for the same underlying step quality. The 2026-08-02 audit's headline
"~30% of tracks discarded" is this number, and it is the one that misleads.

``steps_per_track`` is the tracker's own fragmentation on the same data. It is here because
the two move together: a position/channel where tracking struggles produces both short tracks
and area jumps, since a re-link onto a different cell IS an area discontinuity. A jump rate
that is explained by fragmentation is a tracking statement, not a threshold statement.

Usage
-----
    python scripts/measure_jump_gate.py <experiment> --out <dir>
    python scripts/measure_jump_gate.py <experiment> --out <dir> --limit 5   # sample positions
    python scripts/measure_jump_gate.py <experiment> --out <dir> --channels GFP mCherry
    python scripts/measure_jump_gate.py --self-check
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# The counters growth_analysis itself records in its `*_jump_gate.json` sidecar. Recomputing
# these must agree with the runner EXACTLY (asserted by --self-check and by the
# maintainers' test suite); the noise columns below are additional and have no
# counterpart in the sidecar.
RUNNER_COUNTERS = (
    "tracks_eligible",
    "steps",
    "steps_over_gate",
    "tracks_with_jump",
    "tracks_discarded_whole",
)


def gate_stats(
    track_csv: pd.DataFrame,
    *,
    gate_per_frame: float,
    min_image_number: int,
    truncate_at_jump: bool = False,
) -> dict:
    """Recompute the jump-gate counters for one lineage table.

    Deliberately the same three lines as ``growth_analysis._gate_and_fit_lineage_table``: tracks
    shorter than ``min_image_number`` are not eligible at all, a step is over the gate when
    ``|diff(log(area))| / diff(frame) > gate`` (the runner's own ``_per_frame_log_steps``, so a
    gap in frame numbers is not a jump and a repeated frame always is), and a track is discarded whole when no inter-jump segment
    reaches ``min_image_number`` — or, under ``truncate_at_jump``, when the prefix before the
    FIRST jump is too short, since that policy keeps nothing after it (the
    measurement used the split policy whatever the experiment's setting, so a 2-then-10
    track counted as kept where a truncating run discards it). Pixel size cancels in the difference of logs, so it is not
    a parameter here even though the runner multiplies by it.

    Equivalence with the runner is asserted by --self-check and by the maintainers'
    test suite, which run both over the same synthetic table.
    """
    from friendchip.runners.growth_analysis import _per_frame_log_steps

    n_eligible = n_steps = n_over = n_with_jump = n_dropped = 0
    all_steps: list[np.ndarray] = []
    for _, track in track_csv.groupby("trackID", sort=False):
        if len(track) < min_image_number:
            continue
        track = track.sort_values("frame")
        with np.errstate(divide="ignore", invalid="ignore"):
            log_area = np.log(track["area"].to_numpy(dtype=float))
        steps, nonincreasing = _per_frame_log_steps(log_area, track["frame"].to_numpy())
        jumps = np.where(np.abs(steps) > gate_per_frame)[0]
        n_eligible += 1
        n_steps += max(len(log_area) - 1, 0)
        n_over += len(jumps)
        # A repeated frame has no elapsed time, so it is no evidence about noise.
        all_steps.append(steps[~nonincreasing])
        if len(jumps) == 0:
            continue
        n_with_jump += 1
        if truncate_at_jump:
            # Only the prefix up to and including the first jump's left frame survives.
            if int(jumps[0]) + 1 < min_image_number:
                n_dropped += 1
            continue
        # Segment lengths between consecutive jumps, including the head and the tail.
        bounds = [0, *(int(j) + 1 for j in jumps), len(log_area)]
        seg_lengths = np.diff(bounds)
        if not (seg_lengths >= min_image_number).any():
            n_dropped += 1

    # The measurement noise the gate is being asked to cut through. The gate is derived from a
    # BIOLOGICAL ceiling (a ~25-minute doubling) and knows nothing about how noisy the area
    # series is, so its cost is set by this ratio and not by the threshold alone — measured
    # 2026-08-22, it swings ~40x across channels and splits of one experiment at a fixed gate.
    steps_concat = np.concatenate(all_steps) if all_steps else np.array([])
    noise = float(np.median(np.abs(steps_concat))) if steps_concat.size else float("nan")
    return {
        "tracks_eligible": n_eligible,
        "steps": n_steps,
        "steps_over_gate": n_over,
        "tracks_with_jump": n_with_jump,
        "tracks_discarded_whole": n_dropped,
        "median_abs_dln_area": noise,
        "gate_to_noise": gate_per_frame / noise if noise else float("nan"),
    }


def _settings(experiment: Path):
    from friendchip.config.store import load_config
    from friendchip.runners.growth_analysis import _build_settings

    config = load_config(str(experiment / "friendchip_config.json"))
    settings = _build_settings(config)
    gate = settings.max_step_growth_rate_per_hour * settings.time_between_images_min / 60.0
    return config, settings, gate


def _split_selector(splits):
    """A predicate over a split directory name ("" = the unsplit lineage/).

    ``None``/empty selects everything. An explicit selection is matched on the SAME
    normalised token the runners resolve split directories by, so ``--splits starvedDrug``
    finds ``starveddrug/``; and it excludes the unsplit table, a legacy full-span run that
    sits beside the split ones, unless ``__root__`` is named.
    """
    from friendchip.io.splits import ROOT_SPLIT_TOKEN, _normalize_token

    if not splits:
        return lambda split: True
    wanted = {_normalize_token(s) for s in splits if s and s != ROOT_SPLIT_TOKEN}
    want_root = ROOT_SPLIT_TOKEN in splits
    return lambda split: want_root if not split else _normalize_token(split) in wanted


def _lineage_tables(experiment: Path, channels, splits, limit):
    """Yield (position, channel, split, csv_path) for every pre-gate lineage table."""
    from friendchip.runners._helpers import channel_lineages

    selected = _split_selector(splits)
    tracking = experiment / "Tracking"
    positions = sorted(p for p in tracking.glob("Pos*") if p.is_dir())
    if limit:
        positions = positions[:limit]
    for pos in positions:
        for ch_dir in sorted(p for p in pos.iterdir() if p.is_dir()):
            if channels and ch_dir.name not in channels:
                continue
            # Split experiments nest one more level; an unsplit one has lineage/ directly.
            # A split folder is any child outside the door's exclude set, so a
            # `lineage --test` leftover (`Verifications/`) is not one.
            for lin in channel_lineages(pos, ch_dir.name):
                csv = lin.raw_csv
                if not csv.exists():
                    continue
                split = lin.split or ""
                if not selected(split):
                    continue
                yield pos.name, ch_dir.name, split, csv


def measure(experiment: Path, out: Path, *, channels, splits, limit) -> int:
    config, settings, gate = _settings(experiment)
    print(f"{experiment.name}: gate {gate:.5f}/frame = {settings.max_step_growth_rate_per_hour:.3f} h^-1 "
          f"({settings.time_between_images_min:g} min/frame), min_image_number={settings.min_image_number}, "
          f"truncate_at_jump={settings.truncate_at_jump}")

    rows = []
    for pos, ch, split, csv in _lineage_tables(experiment, channels, splits, limit):
        table = pd.read_csv(csv, usecols=["trackID", "frame", "area"])
        stats = gate_stats(
            table,
            gate_per_frame=gate,
            min_image_number=settings.min_image_number,
            truncate_at_jump=settings.truncate_at_jump,
        )
        steps, elig = stats["steps"], stats["tracks_eligible"]
        rows.append(
            {
                "position": pos,
                "channel": ch,
                "split": split,
                **stats,
                "steps_over_gate_pct": 100 * stats["steps_over_gate"] / steps if steps else np.nan,
                "truncated_pct": 100 * stats["tracks_with_jump"] / elig if elig else np.nan,
                "discarded_whole_pct": 100 * stats["tracks_discarded_whole"] / elig if elig else np.nan,
                "steps_per_track": steps / elig if elig else np.nan,
            }
        )
        print(f"  {pos}/{ch}/{split or '-'}: {rows[-1]['steps_over_gate_pct']:5.2f}% of "
              f"{steps} steps over gate, {rows[-1]['discarded_whole_pct']:5.1f}% of {elig} tracks discarded")

    if not rows:
        print("error: no track_output_strack.csv found under Tracking/"
              + (f" for splits {splits}" if splits else ""), file=sys.stderr)
        return 2

    df = pd.DataFrame(rows)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "jump_gate_measurements.csv", index=False)

    print("\nBy split x channel (median across positions):")
    summary = df.groupby(["split", "channel"], dropna=False).agg(
        n=("position", "size"),
        steps_over_gate_pct=("steps_over_gate_pct", "median"),
        discarded_whole_pct=("discarded_whole_pct", "median"),
        steps_per_track=("steps_per_track", "median"),
        median_abs_dln_area=("median_abs_dln_area", "median"),
        gate_to_noise=("gate_to_noise", "median"),
    )
    print(summary.round(2).to_string())
    summary.to_csv(out / "jump_gate_by_split_channel.csv")

    # The relationship that decides whether the gate is reporting a threshold problem or a
    # tracking problem — reported per split x channel, because split length caps track length
    # and would otherwise manufacture the correlation on its own.
    print("\nSpearman(steps_over_gate_pct, steps_per_track) within each split x channel:")
    for (split, channel), grp in df.groupby(["split", "channel"], dropna=False):
        if len(grp) < 4:
            continue
        rho = grp["steps_over_gate_pct"].corr(grp["steps_per_track"], method="spearman")
        print(f"  {str(split) or '-':<8} {channel:<8} rho={rho:+.3f}  n={len(grp)}")

    (out / "jump_gate_context.json").write_text(
        json.dumps(
            {
                "experiment": str(experiment),
                "gate_per_frame": gate,
                "max_step_growth_rate_per_hour": settings.max_step_growth_rate_per_hour,
                "time_between_images_min": settings.time_between_images_min,
                "min_image_number": settings.min_image_number,
                "truncate_at_jump": settings.truncate_at_jump,
                "positions_measured": int(df["position"].nunique()),
                "splits_selected": list(splits) if splits else None,
                "splits_measured": sorted(df["split"].unique().tolist()),
                "sampled": bool(limit),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nWrote {out}/jump_gate_measurements.csv ({len(df)} rows).")
    return 0


def self_check() -> int:
    """Assert this recomputation agrees with the runner's own gate, on one synthetic table."""
    import tempfile

    from friendchip.runners.growth_analysis import _gate_and_fit_lineage_table

    rng = np.random.default_rng(20260822)
    rows = []
    for tid in range(30):
        n = int(rng.integers(6, 40))
        area = 100 * np.exp(np.cumsum(rng.normal(0.02, 0.05, n)))
        if tid % 3 == 0:  # plant a hard jump in a third of the tracks
            area[n // 2 :] *= 4.0
        rows += [{"trackID": tid, "frame": f, "area": a} for f, a in enumerate(area, start=1)]
    table = pd.DataFrame(rows)

    gate = 1.6635532333438685 * 5.0 / 60.0
    ok = True
    for truncate in (False, True):
        with tempfile.TemporaryDirectory() as tmp:
            # _gate_and_fit_lineage_table writes an _updated.csv beside its input — keep that in temp.
            # lineage-door-exempt: the self-check WRITES this table into a temp dir
            csv = Path(tmp) / "track_output_strack.csv"
            table.to_csv(csv, index=False)
            runner_stats: dict = {}
            _gate_and_fit_lineage_table(
                str(csv),
                min_image_number=5,
                pixel_size_um=0.13,
                frame_interval_min=5.0,
                truncate_at_jump=truncate,
                max_step_growth_rate_per_hour=1.6635532333438685,
                stats=runner_stats,
            )
        mine = gate_stats(
            table, gate_per_frame=gate, min_image_number=5, truncate_at_jump=truncate
        )
        print(f"truncate_at_jump={truncate}:")
        for key in RUNNER_COUNTERS:
            value, theirs = mine[key], runner_stats[key]
            flag = "ok " if value == theirs else "MISMATCH"
            if value != theirs:
                ok = False
            print(f"  {flag} {key:<24} here={value:<8} runner={theirs}")
    print("\nself-check PASSED" if ok else "\nself-check FAILED")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("experiment", nargs="?", type=Path, help="experiment directory")
    ap.add_argument("--out", type=Path, help="output directory (required; never the experiment)")
    ap.add_argument("--channels", nargs="*", default=None, help="restrict to these channels")
    ap.add_argument("--splits", nargs="*", default=None, help="restrict to these splits")
    ap.add_argument("--limit", type=int, default=0, help="measure only the first N positions")
    ap.add_argument("--self-check", action="store_true", help="verify agreement with the runner")
    args = ap.parse_args()

    if args.self_check:
        return self_check()
    if not args.experiment or not args.out:
        ap.error("give an experiment directory and --out")
    if not (args.experiment / "friendchip_config.json").exists():
        print(f"error: no friendchip_config.json in {args.experiment}", file=sys.stderr)
        return 2
    from _scratch_out import out_inside_experiment

    refusal = out_inside_experiment(args.experiment, args.out)
    if refusal:
        print(f"error: {refusal}", file=sys.stderr)
        return 2
    return measure(
        args.experiment, args.out, channels=args.channels, splits=args.splits, limit=args.limit
    )


if __name__ == "__main__":
    raise SystemExit(main())
