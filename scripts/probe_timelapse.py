"""READ-ONLY. Per experiment: positions, per-frame acquisition times, interval, gaps, old-config extract.

Output: <scratch>/timelapse_probe.json. Runs in the bioio env (liffile + nd2 + friendchip).
"""

import contextlib
import csv
import datetime as dt
import io
import json
import os
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from friendchip.config.store import default_config
from friendchip.image.channels import normalize_channel_names
from friendchip.inspect import lif_frame_times  # one copy

NOMINAL_MIN = 5.0
EXP_SECTIONS = (
    "paths",
    "experiment",
    "positions",
    "channels",
    "splits",
    "crop_stabilisation",
    "bio2tiff",
    "movies.timelapse_labels",
    "movies.lif_splits",
    "analysis.factors",
    "notifications",
    "schema_version",
    "friendchip_version",
    "last_updated",
    "movies.positions",
    "movies.channels",
    "movies.frame_range",
    "movies.lif_frame_range",
    "slurm",
)


def flat(d, pre=""):
    for k, v in d.items():
        p = f"{pre}{k}"
        if isinstance(v, dict) and v:
            yield from flat(v, p + ".")
        else:
            yield p, v


def read_lif(path):
    from liffile import LifFile

    positions = []
    chans = []
    with LifFile(path) as lf:
        for i, im in enumerate(lf.images, 1):
            c = int(im.sizes.get("C", 1))
            nt = int(im.sizes.get("T", 1))
            per_frame = [t.astype(dt.datetime) for t in lif_frame_times(im)]
            # One slot per frame: a short TimeStampList leaves the TAIL untimed, and
            # says so with None rather than a shorter list.
            per_frame = per_frame + [None] * (nt - len(per_frame)) if per_frame else []
            x = im.coords.get("X")
            px_um = (
                round(float(x[1] - x[0]) * 1e6, 6)
                if x is not None and len(x) > 1
                else None
            )
            positions.append(
                dict(
                    index=i,
                    scene=im.path,
                    group=im.path.split("/", 1)[0] if "/" in im.path else "",
                    n_frames=nt,
                    channels=c,
                    times=per_frame,
                    px_um=px_um,
                )
            )
        if lf.images:
            ch_el = lf.images[0].xml_element.find(".//Channels")
            if ch_el is not None:
                chans = [c.get("LUTName") or c.get("Name") or "" for c in ch_el]
    return positions, chans


def read_nd2(path):
    import nd2

    f = nd2.ND2File(path)
    sizes = f.sizes
    nT, nP = sizes.get("T", 1), sizes.get("P", 1)
    names = [None] * nP
    for loop in f.experiment:
        if loop.type == "XYPosLoop":
            for j, pt in enumerate(loop.parameters.points[:nP]):
                names[j] = pt.name
    group = ""
    groups = []
    for n in names:
        if n:
            group = n
        groups.append(group)
    times = [[None] * nT for _ in range(nP)]
    t0 = None
    try:
        for ev in f.events():
            if "T Index" in ev and "P Index" in ev:
                times[ev["P Index"]][ev["T Index"]] = ev["Time [s]"]
    except Exception as e:  # noqa: BLE001 - probe: nd2 events are best-effort; timing then reads as absent
        print("  events failed:", e)
    try:
        t0 = f.frame_metadata(0).channels[0].time.absoluteJulianDayNumber
    except (AttributeError, IndexError, TypeError):
        t0 = None
    base = (
        dt.datetime(2000, 1, 1) + dt.timedelta(days=t0 - 2451544.5)
        if t0
        else dt.datetime(2000, 1, 1)
    )
    positions = []
    px = None
    with contextlib.suppress(AttributeError, TypeError, ValueError):
        px = round(float(f.voxel_size().x), 6)
    for p in range(nP):
        # Keep a None slot for a frame whose event is absent (or unread after a
        # partial events() failure): compacting them shifted every later frame
        # one slot earlier, and the index IS the frame identity.
        tt = [None if s is None else base + dt.timedelta(seconds=s) for s in times[p]]
        positions.append(
            dict(
                index=p + 1,
                scene=names[p] or f"P{p + 1}",
                group=groups[p],
                n_frames=nT,
                channels=sizes.get("C", 1),
                times=tt,
                px_um=px,
            )
        )
    chans = (
        [c.channel.name for c in f.metadata.channels]
        if f.metadata and f.metadata.channels
        else []
    )
    period = None
    for loop in f.experiment:
        if loop.type == "TimeLoop":
            period = dict(
                period_min=loop.parameters.periodMs / 60000,
                min=loop.parameters.periodDiff.min / 60000,
                max=loop.parameters.periodDiff.max / 60000,
            )
    f.close()
    return positions, chans, period


def analyse(positions):
    """Per position: elapsed minutes per frame from the experiment's first timestamp, intervals, gaps.

    ``elapsed_min[i]`` is frame ``i + 1`` — one slot per frame, ``None`` where the
    file carries no timestamp (listed again in ``missing_time_frames``). Gaps are
    labelled with the absolute frame number after them.
    """
    all_t = [t for p in positions for t in p["times"] if t is not None]
    if not all_t:
        return None
    t_start = min(all_t)
    out = []
    for p in positions:
        el = [
            None if t is None else (t - t_start).total_seconds() / 60
            for t in p["times"]
        ]
        timed = [(i + 1, x) for i, x in enumerate(el) if x is not None]
        # The interval is measured over ADJACENT timed frames only; a pair that
        # straddles untimed frames is spread over several periods.
        steps = [
            (fa, fb, xb - xa)
            for (fa, xa), (fb, xb) in zip(timed, timed[1:], strict=False)
        ]
        d = [x for fa, fb, x in steps if fb == fa + 1]
        med = statistics.median(d) if d else None
        # A pause is time beyond what the frames between would have taken: for
        # adjacent frames this is the old `x > 2 * med`.
        gaps = [
            (fb, round(x, 1)) for fa, fb, x in steps if med and x > (fb - fa + 1) * med
        ]  # absolute frame number AFTER the gap
        present = [t for t in p["times"] if t is not None]
        out.append(
            dict(
                index=p["index"],
                scene=p["scene"],
                group=p["group"],
                n_frames=p["n_frames"],
                n_times=len(timed),
                elapsed_min=[None if x is None else round(x, 2) for x in el],
                missing_time_frames=[i + 1 for i, x in enumerate(el) if x is None],
                interval_median_min=round(med, 3) if med else None,
                gaps=gaps,
                t_first=present[0].isoformat(timespec="seconds") if present else None,
                t_last=present[-1].isoformat(timespec="seconds") if present else None,
                px_um=p.get("px_um"),
            )
        )
    return dict(t_start=t_start.isoformat(timespec="seconds"), positions=out)


def sheet_rows(exp):
    p = Path(exp) / "Metadata.txt"
    if not p.exists():
        return {}
    lines = [ln for ln in p.read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
    delim = ";" if ";" in lines[0] else ","
    out = {}
    for r in csv.DictReader(io.StringIO("\n".join(lines)), delimiter=delim):
        with contextlib.suppress(KeyError, ValueError):
            out[int(r["Position"])] = {k: v for k, v in r.items() if k != "Position"}
    return out


def config_extract(exp):
    """Everything worth keeping from the old configs before they go."""
    ex = {}
    old = Path(exp) / "Old_analysis"
    for name in ("friendchip_config.json",):
        for cp in (Path(exp) / name, old / name):
            if cp.exists():
                cfg = json.loads(cp.read_text())
                dflt = dict(flat(default_config(str(exp))))
                cur = dict(flat(cfg))
                nondef = {
                    k: v
                    for k, v in cur.items()
                    if k in dflt
                    and not any(k == e or k.startswith(e + ".") for e in EXP_SECTIONS)
                    and json.dumps(v, sort_keys=True)
                    != json.dumps(dflt[k], sort_keys=True)
                }
                ex["friendchip_config"] = dict(
                    path=str(cp),
                    version=cfg.get("friendchip_version"),
                    schema=cfg.get("schema_version"),
                    positions=(cfg.get("positions") or {}).get("selected"),
                    channels=(cfg.get("channels") or {}).get("selected"),
                    split_ranges=(cfg.get("splits") or {}).get("split_ranges"),
                    frame_selection=(cfg.get("positions") or {}).get(
                        "mark_and_find_groups_selection"
                    ),
                    crop_positions=sorted(
                        (cfg.get("crop_stabilisation") or {})
                        .get("positions", {})
                        .keys()
                    ),
                    crop_rects=(cfg.get("crop_stabilisation") or {}).get("positions"),
                    factors=(cfg.get("analysis") or {}).get("factors"),
                    timelapse_labels=(cfg.get("movies") or {}).get("timelapse_labels"),
                    time_between_images_min=(cfg.get("growth_analysis") or {}).get(
                        "time_between_images_min"
                    ),
                    non_default_parameters=nondef,
                )
                break
    for name in ("lif2tiff_config.json", "crop_stab_config.json", "config.json"):
        cp = old / name
        if cp.exists():
            try:
                d = json.loads(cp.read_text())
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if name == "lif2tiff_config.json":
                ex["lif2tiff"] = {
                    k: d.get(k)
                    for k in (
                        "mark_and_find_groups_selection",
                        "mark_and_find_groups_splits",
                        "digitizer_bits",
                    )
                }
            elif name == "crop_stab_config.json":
                ex["crop_stab_rects"] = d.get("positions")
            elif isinstance(d, dict) and any(k.startswith("Pos") for k in d):
                ex["legacy_config_rects"] = d
    return ex


def probe(r):
    exp = r["path"]
    raws = sorted(f for f in os.listdir(exp) if f.lower().endswith((".lif", ".nd2")))
    raw = os.path.join(exp, raws[0])
    rec = dict(
        scope=r["scope"],
        pair=r["pair"],
        date=r["date"],
        cls=r["cls"],
        path=exp,
        raw=";".join(raws),
        raw_gb=r["raw_gb"],
    )
    try:
        if raw.lower().endswith(".lif"):
            positions, chans = read_lif(raw)
            period = None
        else:
            positions, chans, period = read_nd2(raw)
        rec["channels_raw"] = chans
        rec["channels"] = normalize_channel_names(chans) if chans else []
        rec["nd2_timeloop"] = period
        rec["timing"] = analyse(positions)
    except Exception as e:  # noqa: BLE001 - probe: a reader crash is recorded per experiment, not fatal to the sweep
        rec["error"] = f"{type(e).__name__}: {e}"
    rec["sheet"] = sheet_rows(exp)
    rec["config_extract"] = config_extract(exp)
    # flags
    fl = []
    tm = rec.get("timing")
    if tm:
        ps = tm["positions"]
        n = len(ps)
        if n != 20:
            fl.append(f"{n} positions")
        nf = sorted({p["n_frames"] for p in ps})
        if len(nf) > 1:
            fl.append(f"frame counts differ {nf}")
        if max(nf) < 600:
            fl.append(f"only {max(nf)} frames (<600)")
        meds = [p["interval_median_min"] for p in ps if p["interval_median_min"]]
        if meds and abs(statistics.median(meds) - NOMINAL_MIN) > 0.1 * NOMINAL_MIN:
            fl.append(f"interval {statistics.median(meds):.2f} min")
        gaps = sorted({g[0] for p in ps for g in p["gaps"]})
        if gaps:
            fl.append(
                f"gap(s) before frame(s) {gaps[:6]}{'…' if len(gaps) > 6 else ''}"
            )
        untimed = sum(len(p["missing_time_frames"]) for p in ps)
        if untimed:
            fl.append(f"{untimed} frame(s) without a timestamp")
        groups = sorted({p["group"] for p in ps if p["group"]})
        # LIF: >1 Mark_and_Find group = separate acquisitions (20250911). ND2: a "group" is just the
        # named first position of a dose block, so only flag when blocks disagree on frame count.
        if len(groups) > 1 and raw.lower().endswith(".lif"):
            fl.append(f"{len(groups)} Mark_and_Find groups")
    else:
        fl.append("no timing")
    rec["flags"] = fl
    rec["irregular"] = bool(fl)
    print(
        ("* " if fl else "  ")
        + f"{r['scope']:5s} {r['date']:11s} {r['pair'][:26]:26s} "
        + "; ".join(fl)
    )
    return rec


def main(scratch: Path) -> None:
    rows = json.loads((scratch / "classified.json").read_text())
    with ThreadPoolExecutor(4) as ex:
        out = list(ex.map(probe, rows))
    (scratch / "timelapse_probe.json").write_text(
        json.dumps(out, indent=1, default=str)
    )
    print(
        f"{len(out)} probed, {sum(o['irregular'] for o in out)} irregular, errors: {[o['date'] for o in out if 'error' in o]}"
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
