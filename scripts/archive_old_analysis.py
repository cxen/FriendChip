"""Archive an experiment's previous analysis under Old_analysis/ and delete regenerable trees.

    archive_old_analysis.py plan   <experiment-dir>...   # read-only manifest, no walk
    archive_old_analysis.py move   <experiment-dir>...   # KEEP -> Old_analysis/ (configs COPIED, rest MOVED)
    archive_old_analysis.py delete <experiment-dir>...   # walk each DELETE tree fully, then unlink

HARD RULES (not configurable):
  * A path matching *.lif / *.nd2 / *.lifext is NEVER unlinked, moved or renamed. Every unlink
    goes through `_unlink`, which re-checks the name. A DELETE directory is walked completely
    BEFORE anything in it is removed; if a raw file is anywhere inside, the whole directory is
    skipped and reported. No `rm -rf`, no shutil.rmtree.
  * A symlink at the top level is LINK: reported, never followed, moved or deleted. No walk
    starts from a symlink, and every delete root must resolve inside the experiment.
  * A directory is moved only after a full walk finds no raw file anywhere inside it.
  * Anything the classifier does not recognise is UNKNOWN: reported, never touched.
  * Metadata*.txt, samples.csv, strains.csv, *.txt notes are never touched.
Every phase appends a JSON-lines log to <experiment>/Old_analysis/_cleanup_log.jsonl.
"""

from __future__ import annotations

import fnmatch
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

UNLINK_THREADS = 16

RAW = ("*.lif", "*.nd2", "*.lifext")
PROTECT_FILES = (
    "Metadata*.txt",
    "samples.csv",
    "strains.csv",
    "*.txt",
    ".nfs*",
    ".sync.ffs_db",
)
PROTECT_DIRS = ("Old_analysis", "1.5x zoom test")
# Configs are COPIED into Old_analysis and left in place (the importer / migrate still need them).
COPY_FILES = (
    "*config*.json",
    "config.json",
    "run_pipeline.sh",
    "*.json.old",
    "run_pipeline.sh.old",
    "Metadata.txt.old",
    "cm_concentrations.csv",
)
KEEP_FILES = (
    "growth*",
    "*.log",
    "*.csv",
    "*.png",
    "*.pdf",
    "*.py",
    "*.md",
    "*.R",
    "*.xlsx",
    "*.ipynb",
    "Phase_growth*",
    "greulich*",
    "normalized*",
    "old_*",
)
KEEP_DIRS = (
    "growth*",
    "Growth_rates_analysis*",
    "*partner_fraction_radius*",
    "*_micron_analysis*",
    "Logs",
    "logs*",
    ".friendchip",
    "radius_analysis*",
    "Optical_flow_GR",
    "__marimo__",
    "Nearby_prot",
    "GFP_compute",
    "growth_significance_results",
    "growth_y_correlation",
)
# Trees that hold both the dataset (csv/json) and heavy regenerables: kept selectively.
PARTIAL_DIRS = (
    "segmentation_and_tracking*",
    "Tracking",
    "Tracking_bak",
    "_backup_pre_absolute_frames",
    "Microfluidics_analyses_backup_*",
    "Abhi analysis",
)
DELETE_DIRS = (
    "Tiff*",
    "Pre_china",
    "Segmentation_masks*",
    "Movies*",
    "Denoised_images",
    "Optical_flow_analysis",
    "checkpoints",
    "no_momentum",
    "track_movies",
)
DELETE_FILES = (
    "checkpoint*.pkl",
    ".DS_Store",
    "._*",
    "Thumbs.db",
    "desktop.ini",
    "*.h5",
    "*.mp4",
    "*.tif",
    "*.tiff",
    ".~lock.*",
    "*.tmp",
)
# Inside PARTIAL trees. "Verifications" in both drop lists is a copy of
# io.splits.VERIFICATIONS_DIR_NAME (this script is stdlib-only), held to it by a
# test in the maintainers' suite.
P_KEEP_FILES = ("*.csv", "*.json", "*.log", "*.midap", "*.txt", "*config*")
P_DROP_DIRS = (
    "tracking_output",
    "checkpoints",
    "proximity_visualizations",
    "density_visualizations",
    "momentum_vis",
    "proximity_debug",
    "masks",
    "Verifications",
    "Tracking_verification",
    "*trackID_*",
    "most_*_growth_*",
    "extreme_growth_analysis",
    "negative_growth_analysis_*",
    "high_momentum_cells",
    "Movies",
    "Segmentation_masks",
    "Tiff*",
)
# Inside KEPT trees under Old_analysis/ (growth-rate outputs): regenerable renders + intermediates.
K_DROP_DIRS = (
    ".radius_parts_*",
    "movies",
    "radius_movies",
    "Movies",
    "Verifications",
    "single_track",
)
K_DROP_FILES = (
    "*.mp4",
    "*.h5",
    "*.tif",
    "*.tiff",
    "*.jpeg",
    "*.jpg",
    ".DS_Store",
    "._*",
)
P_DROP_FILES = (
    "*.h5",
    "*.mp4",
    "*.tif",
    "*.tiff",
    "*.jpeg",
    "*.jpg",
    "*.pkl",
    "*.tmp",
    ".~lock.*",
    "*.csv#",
    ".DS_Store",
    "._*",
)


def m(name, pats):
    return any(
        fnmatch.fnmatch(name, p) or fnmatch.fnmatch(name.lower(), p.lower())
        for p in pats
    )


def is_raw(name):
    return m(name, RAW)


class Refuse(RuntimeError):
    pass


def _unlink(p: Path, log, dry):
    if is_raw(p.name):
        raise Refuse(f"REFUSING to unlink raw file {p}")
    if not dry:
        try:
            sz = p.stat().st_size
        except OSError:
            sz = 0
        p.unlink()
        log("unlink", str(p), bytes=sz)
        return sz
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _unlink_many(files, log):
    """Parallel unlink after the tree has been fully walked and raw-checked. Raw check repeats per file."""
    for f in files:
        if is_raw(f.name):
            raise Refuse(f"REFUSING to unlink raw file {f}")

    def one(f):
        try:
            sz = f.stat().st_size
        except OSError:
            sz = 0
        if is_raw(f.name):
            raise Refuse(f"REFUSING to unlink raw file {f}")
        f.unlink()
        return sz

    total = 0
    with ThreadPoolExecutor(UNLINK_THREADS) as ex:
        for f, sz in zip(files, ex.map(one, files), strict=True):
            log("unlink", str(f), bytes=sz)
            total += sz
    return total


def _rmdir_empty(p: Path, log, dry):
    if not dry:
        try:
            p.rmdir()
            log("rmdir", str(p))
        except OSError as e:
            log("rmdir-failed", str(p), error=str(e))


def walk_collect(root: Path):
    """Full walk; returns (files, dirs_bottom_up, raw_found). Never follows symlinks."""
    files, dirs, raw = [], [], []
    for dp, _dn, fn in os.walk(root, topdown=False, followlinks=False):
        for f in fn:
            fp = Path(dp) / f
            if is_raw(f):
                raw.append(fp)
            files.append(fp)
        dirs.append(Path(dp))
    return files, dirs, raw


def _refuse_unsafe_root(root: Path, within: Path | None):
    """A walk that deletes must not start at a link or outside ``within``.

    ``os.walk(followlinks=False)`` stops descendant links only; a symlink passed
    as the ROOT is walked through, so its target's files were unlinked.
    """
    if root.is_symlink():
        raise Refuse(f"REFUSING to walk symlink {root}")
    if within is not None and not root.resolve().is_relative_to(within.resolve()):
        raise Refuse(f"REFUSING {root}: resolves outside {within}")


def delete_tree(root: Path, log, dry, within: Path | None = None):
    try:
        _refuse_unsafe_root(root, within)
    except Refuse as exc:
        log("REFUSE-LINK", str(root), error=str(exc))
        return 0, 0, []
    files, dirs, raw = walk_collect(root)
    if raw:
        log("SKIP-DIR-CONTAINS-RAW", str(root), raw=[str(r) for r in raw])
        return 0, 0, raw
    total = (
        _unlink_many(files, log)
        if not dry
        else sum(_unlink(f, log, dry) for f in files)
    )
    for d in dirs:
        _rmdir_empty(d, log, dry)
    return total, len(files), raw


def _move_is_raw_free(src: Path, log) -> bool:
    """Walk a directory fully before moving it; refuse if raw is inside.

    Moving a tree renames every raw file in it, which the hard rules forbid —
    and the delete phase's raw check only ran after the move had happened.
    """
    if not src.is_dir() or src.is_symlink():
        return True
    _files, _dirs, raw = walk_collect(src)
    if raw:
        log("SKIP-DIR-CONTAINS-RAW", str(src), raw=[str(r) for r in raw])
        return False
    return True


def classify_top(e: os.DirEntry):
    n = e.name
    if is_raw(n):
        return "PROTECT-RAW"
    if e.is_symlink():
        return "LINK"
    if e.is_dir(follow_symlinks=False):
        if m(n, PROTECT_DIRS):
            return "PROTECT"
        if m(n, PARTIAL_DIRS):
            return "PARTIAL"
        if m(n, DELETE_DIRS):
            return "DELETE"
        if m(n, KEEP_DIRS):
            return "KEEP"
        return "UNKNOWN"
    if m(n, (".DS_Store", "._*", "Thumbs.db", "desktop.ini", ".~lock.*")):
        return "DELETE"
    if m(n, PROTECT_FILES) and not m(n, COPY_FILES):
        return "PROTECT"
    if m(n, COPY_FILES):
        return "COPY"
    if m(n, DELETE_FILES):
        return "DELETE"
    if m(n, KEEP_FILES):
        return "KEEP"
    return "UNKNOWN"


def partial_plan(root: Path, rel_depth0: int):
    """Decide per entry inside a PARTIAL tree. Returns list of (path, action) for files and drop-dirs."""
    out = []
    for dp, dn, fn in os.walk(root, topdown=True, followlinks=False):
        d = Path(dp)
        keep_dn = []
        for sub in dn:
            if is_raw(sub):
                keep_dn.append(sub)
                continue
            if m(sub, P_DROP_DIRS):
                out.append((d / sub, "DELETE-DIR"))
            else:
                keep_dn.append(sub)
        dn[:] = keep_dn
        for f in fn:
            fp = d / f
            if is_raw(f):
                out.append((fp, "PROTECT-RAW"))
                continue
            if m(f, P_DROP_FILES):
                out.append((fp, "DELETE"))
            elif m(f, P_KEEP_FILES) or fnmatch.fnmatch(f.lower(), "*.png"):
                out.append((fp, "KEEP"))
            else:
                out.append((fp, "UNKNOWN"))
    return out


def prune_partial(root: Path, name: str, phase: str, log, exp: Path, old: Path):
    items = partial_plan(root, 0)
    keep = [p for p, a in items if a == "KEEP"]
    dele = [p for p, a in items if a == "DELETE"]
    ddirs = [p for p, a in items if a == "DELETE-DIR"]
    unk = [p for p, a in items if a == "UNKNOWN"]
    praw = [p for p, a in items if a == "PROTECT-RAW"]
    where = str(root.relative_to(exp))
    print(
        f"   PARTIAL {where}: keep {len(keep)} files, delete {len(dele)} files + {len(ddirs)} dirs, unknown {len(unk)}, raw {len(praw)}"
    )
    for u in unk[:15]:
        log("UNKNOWN", str(u))
    if praw:
        log("SKIP-DIR-CONTAINS-RAW", str(root), raw=[str(r) for r in praw])
        return
    if phase == "delete":
        tot = 0
        n = 0
        present = [p for p in dele if p.exists()]
        tot += _unlink_many(present, log)
        n += len(present)
        for dd in ddirs:
            if dd.exists():
                b, k, raw = delete_tree(dd, log, dry=False, within=exp)
                tot += b
                n += k
        if not unk:
            for dp, dn, fn in os.walk(root, topdown=False):
                if not dn and not fn and Path(dp) != root:
                    _rmdir_empty(Path(dp), log, dry=False)
        print(f"   DELETED inside {where}: {n} files {tot / 1e9:.2f} GB")


def prune_kept(old: Path, phase: str, log):
    """Walk every KEEP tree under Old_analysis/ (PARTIAL trees are handled by prune_partial)."""
    dele, ddirs, raw = [], [], []
    for e in sorted(os.scandir(old), key=lambda x: x.name):
        if not e.is_dir(follow_symlinks=False) or m(e.name, PARTIAL_DIRS):
            continue
        for dp, dn, fn in os.walk(e.path, topdown=True, followlinks=False):
            d = Path(dp)
            keep_dn = []
            for sub in dn:
                if is_raw(sub):
                    keep_dn.append(sub)
                    continue
                if m(sub, K_DROP_DIRS):
                    ddirs.append(d / sub)
                else:
                    keep_dn.append(sub)
            dn[:] = keep_dn
            for f in fn:
                if is_raw(f):
                    raw.append(d / f)
                elif m(f, K_DROP_FILES):
                    dele.append(d / f)
    print(
        f"   KEPT-TREES prune: delete {len(dele)} files + {len(ddirs)} dirs, raw {len(raw)}"
    )
    if raw:
        log("SKIP-DIR-CONTAINS-RAW", str(old), raw=[str(r) for r in raw])
        return
    if phase == "delete":
        tot = _unlink_many(dele, log)
        n = len(dele)
        for dd in ddirs:
            if dd.exists():
                b, k, r = delete_tree(dd, log, dry=False, within=old)
                tot += b
                n += k
        print(f"   DELETED in kept trees: {n} files {tot / 1e9:.2f} GB")


def run(phase: str, exp: Path):
    exp = exp.resolve()
    old = exp / "Old_analysis"
    dry = phase == "plan"
    logf = None

    def log(kind, path, **kw):
        rec = {
            "t": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "phase": phase,
            "kind": kind,
            "path": path,
            **kw,
        }
        if logf:
            logf.write(json.dumps(rec, ensure_ascii=False) + "\n")
            logf.flush()
        if kind.startswith(("SKIP", "REFUSE", "UNKNOWN", "error")):
            print("   !!", kind, path, kw)

    if not dry:
        old.mkdir(exist_ok=True)
        logf = open(old / "_cleanup_log.jsonl", "a", encoding="utf-8")  # noqa: SIM115 - held open across the run, closed at the end
    raws = [e.name for e in os.scandir(exp) if is_raw(e.name)]
    if not raws:
        print(
            f"!! {exp}: no raw .lif/.nd2 at top level — refusing to touch this directory"
        )
        return
    print(f"\n### {exp}  raw={raws}")
    entries = sorted(os.scandir(exp), key=lambda e: e.name)
    plan = [(e, classify_top(e)) for e in entries]
    for e, act in plan:
        if act in ("PROTECT-RAW", "PROTECT"):
            continue
        src = exp / e.name
        dst = old / e.name
        if act == "UNKNOWN":
            log("UNKNOWN", str(src))
            continue
        if act == "LINK":
            log("SKIP-LINK", str(src), target=os.readlink(src))
            continue
        if act == "COPY":
            print(f"   COPY   {e.name}")
            if phase == "move" and not dst.exists():
                shutil.copy2(src, dst)
                log("copy", str(src), to=str(dst))
        elif act == "KEEP":
            print(f"   MOVE   {e.name}{'/' if e.is_dir() else ''}")
            if phase == "move":
                if dst.exists():
                    log("SKIP-EXISTS", str(dst))
                    continue
                if not _move_is_raw_free(src, log):
                    continue
                os.replace(src, dst)
                log("move", str(src), to=str(dst))
        elif act == "DELETE":
            if e.is_dir():
                if phase == "delete":
                    b, n, raw = delete_tree(src, log, dry=False, within=exp)
                    print(
                        f"   DELETED {e.name}/  {n} files  {b / 1e9:.2f} GB  {'RAW FOUND — SKIPPED' if raw else ''}"
                    )
                else:
                    print(f"   DELETE {e.name}/  (walk-then-unlink at delete time)")
            else:
                print(f"   DELETE {e.name}")
                if phase == "delete":
                    _unlink(src, log, dry=False)
        elif act == "PARTIAL":
            if phase == "move":
                if dst.exists():
                    log("SKIP-EXISTS", str(dst))
                elif _move_is_raw_free(src, log):
                    os.replace(src, dst)
                    log("move", str(src), to=str(dst))
                print(f"   MOVE   {e.name}/  (whole tree; pruned in the delete phase)")
                continue
            prune_partial(src, e.name, phase, log, exp, old)
    # PARTIAL trees already moved under Old_analysis/ are pruned there (plan + delete phases).
    if phase != "move" and old.is_dir():
        prune_kept(old, phase, log)
        for e in sorted(os.scandir(old), key=lambda x: x.name):
            if (
                e.is_dir(follow_symlinks=False)
                and m(e.name, PARTIAL_DIRS)
                and not is_raw(e.name)
            ):
                prune_partial(Path(e.path), e.name, phase, log, exp, old)
    if logf:
        logf.close()


if __name__ == "__main__":
    phase, dirs = sys.argv[1], sys.argv[2:]
    assert phase in ("plan", "move", "delete"), phase
    for d in dirs:
        run(phase, Path(d))
