"""Remove what an abnormally killed run left behind, and macOS junk files.

Files and directories only, never a process: only this user's directories, and
never one whose creating process is alive. A dry run unless ``apply=True``.

* Temporary frame directories (``/tmp/frames_radius_*``) of a killed movie run.
* `sweep_macos_junk`: ``.DS_Store`` and AppleDouble ``._*`` files in one experiment. A
  ``._*`` file must carry the AppleDouble magic and be small, because raw recordings lie
  beside it.
* `sweep_superseded_tracking`: the per-split tracking folders that a whole-movie
  tracking replaced, once its lineage is built.
* `sweep_left_out_stale_cuts`: the stale cuts of splits that
  ``growth_analysis.selected_splits`` leaves out.
* `sweep_outline_files`: the outline file an earlier version wrote beside every
  mask. Only when asked for.

The two tracking sweeps never follow a symbolic link (`reached_through_link`): in a
scratch copy it can lead into the real experiment. Such a folder is listed in
``skipped``.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from friendchip.io.splits import (
    ROOT_SPLIT_TOKEN,
    superseded_split_folders,
    tracked_channel_dirs,
    tracked_layout,
)
from friendchip.io.tempnames import (
    PID_MARKER,
    RAW_NAME_PARTS,
    is_sweepable_temp_name,
    staging_dir_owner,
)

from .lineage_outputs import (
    SPLIT_CUTS_DIR_NAME,
    channel_lineages,
    split_lineage,
)
from .resume import (
    ACCESSORY_MANIFEST_NAME,
    ACCESSORY_OUTLINE_FILE_SCOPE,
    OUTLINE_FILE_SUFFIX,
    manifest_contradicts_disk,
    read_job_manifest,
)
from .scope import (
    _MASK_SUFFIX_MAP,
    SEGMENTATION_DIR_NAME,
    left_out_stale_cuts,
    logger,
)

FRAME_DIR_GLOBS = ("frames_radius_*", "frames_*", "single_track_frames_*")

#: A frame dir younger than this is assumed to belong to a live render. Only
#: consulted for a directory carrying no owner PID — see `_frame_dir_owner`.
FRAME_DIR_MIN_AGE_S = 15 * 60

#: macOS Finder's per-folder settings file: an exact name, never a pattern.
MACOS_JUNK_NAME = ".DS_Store"
#: `._<name>` sidecars are only junk when they ARE AppleDouble: this magic, and small.
APPLEDOUBLE_PREFIX = "._"
APPLEDOUBLE_MAGIC = b"\x00\x05\x16\x07"
APPLEDOUBLE_MAX_BYTES = 1024 * 1024
#: Never entered. A Trash may hold someone's deleted acquisition, and the rest are
#: the volume's own bookkeeping; none of it is junk this tool can vouch for.
MACOS_DIRS_LEFT_ALONE = frozenset(
    {".Trashes", ".Trash", ".Spotlight-V100", ".fseventsd", ".TemporaryItems"}
)
#: A zip's sidecar folder: removed only once the sweep has emptied it.
MACOS_SIDECAR_DIR = "__MACOSX"

#: The ending of the mask a removable outline file must sit beside.
MASK_SUFFIX = _MASK_SUFFIX_MAP["cp_masks"]

#: Marker embedded in a temp directory's name by `friendchip_tempdir`, so an
#: orphan can be ATTRIBUTED instead of guessed at. Spelled once, in `io.tempnames`.
_PID_MARKER = PID_MARKER


def friendchip_tempdir(  # temp-owner-exempt: factory; callers are checked
    kind: str, **kwargs: Any
) -> str:
    """``tempfile.mkdtemp`` with the creating PID in the directory name.

    The one door for a scratch directory in the system temp area. With the PID, cleanup
    asks whether the creating process still exists instead of guessing from mtime,
    which is wrong in both directions (a slow render looks abandoned, a young orphan
    looks live), and a SIGKILLed run's directories stay attributable.

    Args:
        kind: The directory name's leading part, naming what it holds; the name
            is ``<kind>_fcpid<pid>_<random>``.
        **kwargs: Passed to ``tempfile.mkdtemp`` (``suffix``, ``dir``); not
            ``prefix``, which this sets.

    """
    # This IS the factory: ownership belongs to the caller, and
    # TempDirsAreOwnedByTheirCreatorTests checks every call site of this function
    # exactly as it checks a bare mkdtemp — the indirection is followed, not
    # exempted, so no caller drops out of the rule.
    return tempfile.mkdtemp(  # temp-owner-exempt: factory; callers are checked
        prefix=f"{kind}{_PID_MARKER}{os.getpid()}_", **kwargs
    )


def _frame_dir_owner(name: str) -> int | None:
    """The PID embedded by `friendchip_tempdir`, if this directory carries one."""
    marker = name.find(_PID_MARKER)
    if marker < 0:
        return None
    rest = name[marker + len(_PID_MARKER) :]
    digits = rest.split("_", 1)[0]
    return int(digits) if digits.isdigit() else None


def _temp_roots() -> list[Path]:
    """Where our scratch directories can be, without assuming `/tmp`.

    `tempfile.mkdtemp` honours `TMPDIR`, so hardcoding `/tmp` scans the wrong
    place the moment one is set — and on macOS one always is (a per-user
    `/var/folders/...`), which is the same assumption that put a Ray socket path
    over the AF_UNIX length limit there. `/tmp` stays in the list because a run
    that set `TMPDIR` may still have earlier orphans there.
    """
    roots = [Path(tempfile.gettempdir()), Path("/tmp")]
    seen: set[Path] = set()
    out: list[Path] = []
    for r in roots:
        resolved = r.resolve() if r.exists() else r
        if resolved not in seen:
            seen.add(resolved)
            out.append(r)
    return out


def _is_ours(path: Path) -> bool:
    """Never touch another user's directory.

    `/tmp` is shared, and `frames_*` is not a name only this package can produce.
    The module already promises "only processes owned by the current user are
    considered"; the disk half had no such filter, which is the same shape as
    `ray stop` killing machine-wide with no uid filter.
    """
    try:
        return path.stat().st_uid == os.getuid()
    except OSError:
        return False


@dataclass
class CleanupReport:
    """What cleanup found and, once applied, what it actually removed.

    ``frame_dirs`` lists the candidates, which a dry run would remove. ``removed`` and
    ``failures`` are the outcome. They are separate fields because a delete can fail,
    for example in a directory that cannot be written. Each removal is therefore checked
    on disk and not assumed.

    ``freed_bytes`` is the candidates' total on a dry run, and the bytes confirmed as
    freed once applied.
    """

    frame_dirs: list[Path] = field(default_factory=list)
    freed_bytes: int = 0
    applied: bool = False
    #: Candidates confirmed gone from disk after deletion.
    removed: list[Path] = field(default_factory=list)
    #: ``(directory, reason)`` for a candidate that is still there, whole or in
    #: part. A partial removal is a failure, not a success with a smaller number:
    #: what is left is a truncated frame directory nobody will look at again.
    failures: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.frame_dirs

    @property
    def ok(self) -> bool:
        """True unless a deletion this report applied left something behind."""
        return not self.failures

    def summary(self) -> str:
        if self.empty:
            return "Nothing to clean up."
        size_bytes = self.freed_bytes
        if not self.applied:
            size = f", {size_bytes / 2**20:.0f} MiB" if size_bytes else ""
            return f"Would remove: {len(self.frame_dirs)} frame temp dir(s){size}"
        size = f", {size_bytes / 2**20:.0f} MiB reclaimed" if size_bytes else ""
        if self.failures:
            return (
                f"Removed: {len(self.removed)} of {len(self.frame_dirs)} frame temp "
                f"dir(s){size}; {len(self.failures)} could not be removed"
            )
        return f"Removed: {len(self.removed)} frame temp dir(s){size}"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
    except OSError:
        pass
    return total


@dataclass
class MacosJunkReport:
    """What `sweep_macos_junk` found under one root, and what became of it."""

    root: Path
    applied: bool = False
    found: list[Path] = field(default_factory=list)
    #: `._*` names that are NOT verified AppleDouble: (path, why), left on disk.
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)
    failures: list[tuple[Path, str]] = field(default_factory=list)
    bytes_found: int = 0


def _appledouble_refusal(path: Path, size: int) -> str | None:
    """Why this `._*` file is not verifiably junk, or None when it is."""
    if size > APPLEDOUBLE_MAX_BYTES:
        return f"{size} bytes, too large for a sidecar"
    try:
        with path.open("rb") as fh:
            head = fh.read(len(APPLEDOUBLE_MAGIC))
    except OSError as exc:
        return f"unreadable: {exc}"
    return None if head == APPLEDOUBLE_MAGIC else "no AppleDouble magic"


def _is_macos_junk_name(name: str) -> bool:
    return name == MACOS_JUNK_NAME or name.startswith(APPLEDOUBLE_PREFIX)


def sweep_macos_junk(root: str | Path, *, apply: bool = False) -> MacosJunkReport:
    """Find, and with ``apply`` delete, macOS junk files under one experiment.

    `.DS_Store` by exact name, `._*` only when `_appledouble_refusal` passes it;
    anything else with that prefix is reported in ``skipped`` and left. Regular files
    only: symlinks are neither followed nor removed, and `MACOS_DIRS_LEFT_ALONE` is
    never entered. As in `cleanup`, a removal counts only once disk confirms it.
    """
    root = Path(root)
    report = MacosJunkReport(root=root, applied=apply)
    sidecar_dirs: list[Path] = []
    for path, st in _walk_regular_files(root, _is_macos_junk_name, sidecar_dirs):
        name = path.name
        if name != MACOS_JUNK_NAME:
            refusal = _appledouble_refusal(path, st.st_size)
            if refusal is not None:
                report.skipped.append((path, refusal))
                continue
        report.found.append(path)
        report.bytes_found += st.st_size
    if not apply:
        return report
    _unlink_confirmed(report.found, report.removed, report.failures)
    for directory in sidecar_dirs:
        with contextlib.suppress(OSError):
            directory.rmdir()  # refuses unless empty, which is the point
    return report


@dataclass
class OrphanTempReport:
    """What `sweep_orphan_temps` found under one root, and what became of it.

    Each list holds files and staging directories alike (a directory is shown with
    a trailing ``/`` by the CLI), so every reader of ``found`` / ``skipped`` /
    ``failures`` sees both without a second set of fields to forget.
    """

    root: Path
    applied: bool = False
    found: list[Path] = field(default_factory=list)
    #: Temp-named files and staging directories left on disk: younger than the
    #: floor (a running write looks exactly like an orphan), a staging directory
    #: whose creating process is alive, or one holding a raw-acquisition name.
    #: (path, why)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)
    failures: list[tuple[Path, str]] = field(default_factory=list)
    bytes_found: int = 0


def _walk_regular_files(
    root: Path,
    wanted: Callable[[str], bool],
    sidecar_dirs: list[Path] | None = None,
    staging_dirs: list[Path] | None = None,
):
    """``(path, lstat)`` of each regular file under ``root`` whose NAME ``wanted``
    accepts: no symlink followed or yielded, `MACOS_DIRS_LEFT_ALONE` never entered.
    The one walk both sweeps share. The name is tested BEFORE any lstat: on the CIFS
    share an lstat is a round trip per file, one per TIFF otherwise. ``sidecar_dirs``
    collects any ``__MACOSX`` met. ``staging_dirs``, when given, collects every entry
    named like a run's staging directory (`staging_dir_owner`) and never descends
    into one: its files are the directory's question, decided whole."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in MACOS_DIRS_LEFT_ALONE]
        if staging_dirs is not None:
            staged = [d for d in dirnames if staging_dir_owner(d) is not None]
            staging_dirs.extend(Path(dirpath) / d for d in staged)
            dirnames[:] = [d for d in dirnames if d not in staged]
        if sidecar_dirs is not None and Path(dirpath).name == MACOS_SIDECAR_DIR:
            sidecar_dirs.append(Path(dirpath))
        for name in filenames:
            if not wanted(name):
                continue
            path = Path(dirpath) / name
            try:
                st = path.lstat()
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                yield path, st


def _unlink_confirmed(paths: list[Path], removed: list[Path], failures: list) -> None:
    """Unlink each path; it counts as removed only once disk confirms it."""
    for path in paths:
        error: str | None = None
        try:
            os.unlink(path)
        except OSError as exc:
            error = str(exc)
        if os.path.lexists(path):
            reason = error or "still present after removal"
            failures.append((path, reason))
            logger.warning("cleanup: could not remove %s: %s", path, reason)
        else:
            removed.append(path)


def _staging_tree(path: Path) -> tuple[float, int, str | None]:
    """``(newest mtime, bytes, raw name)`` over a staging directory and everything in it.

    lstat only: a symlink inside counts by its own mtime and is never followed, so
    the walk cannot leave the directory. The newest mtime anywhere, not the
    directory's own: a live run writes into subdirectories, which does not touch the
    top directory's mtime. ``raw name`` is the first entry with a ``lif``/``nd2``
    name part, or None.
    """
    newest = path.lstat().st_mtime
    size = 0
    raw: str | None = None
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for name in (*dirnames, *filenames):
            if raw is None and RAW_NAME_PARTS.intersection(name.lower().split(".")):
                raw = name
            try:
                st = (Path(dirpath) / name).lstat()
            except OSError:
                continue
            newest = max(newest, st.st_mtime)
            if stat.S_ISREG(st.st_mode):
                size += st.st_size
    return newest, size, raw


def _staging_dir_refusal(
    path: Path, cutoff: float, min_age_s: float
) -> tuple[str | None, int]:
    """Why a staging-named entry must stay, or None, and its size in bytes.

    BOTH conditions are required, never one: the creating PID is not alive on this
    host, AND nothing in the tree was modified within ``min_age_s``. A dead PID
    alone is not enough because the experiment may sit on a share another host
    writes to, where the PID names some other machine's process.
    """
    owner = staging_dir_owner(path.name)
    if owner is not None and _alive(owner):
        return f"staging directory of a live process (pid {owner})", 0
    try:
        newest, size, raw = _staging_tree(path)
    except OSError as exc:
        return f"unreadable: {exc}", 0
    if raw is not None:
        return f"holds a raw-acquisition name ({raw})", size
    if newest > cutoff:
        return f"modified within the last {int(min_age_s // 60)} min, may be live", size
    return None, size


def _rmtree_confirmed(paths: list[Path], removed: list[Path], failures: list) -> None:
    """Remove each staging directory; it counts as removed only once disk confirms it.

    No ``ignore_errors``: a partial removal leaves the directory on disk, and that is
    a failure, not a success with a smaller number. ``rmtree`` refuses a symlink and
    unlinks (never follows) one inside the tree.
    """
    for path in paths:
        error: str | None = None
        try:
            shutil.rmtree(path)
        except OSError as exc:
            error = str(exc)
        if os.path.lexists(path):
            reason = error or "still present after removal"
            failures.append((path, reason))
            logger.warning("cleanup: could not remove %s: %s", path, reason)
        else:
            removed.append(path)


def sweep_orphan_temps(
    root: str | Path,
    *,
    apply: bool = False,
    min_age_s: float = FRAME_DIR_MIN_AGE_S,
    now: float | None = None,
) -> OrphanTempReport:
    """Find, and with ``apply`` delete, atomic-writer temps a killed run left.

    A name qualifies only through `is_sweepable_temp_name` (the predicate resume's
    `_count_outputs` uses, which refuses raw `.lif`/`.nd2` names). A file younger than
    ``min_age_s`` goes to ``skipped``: a running write looks exactly like an orphan, and
    the caller separately refuses to delete while a run holds the config. Regular files
    only; symlinks are neither followed nor removed.

    A run's staging DIRECTORY (``<kind>_fcpid<pid>_<random>.partial``, the one
    `growth_significance` swaps its results in from; `staging_dir_owner`) is decided
    whole and never entered by the file sweep: it is removed only when its PID is not
    alive AND nothing in it is younger than ``min_age_s``, and never when anything in
    it carries a ``lif``/``nd2`` name part.

    Args:
        root: The experiment directory to walk.
        apply: Delete what is found; ``False`` only lists it.
        min_age_s: Anything modified more recently than this is left and named.
        now: The clock to measure age against (tests); ``None`` is ``time.time()``.
    """
    root = Path(root)
    report = OrphanTempReport(root=root, applied=apply)
    cutoff = (time.time() if now is None else now) - min_age_s
    staging: list[Path] = []
    for path, st in _walk_regular_files(
        root,
        is_sweepable_temp_name,
        staging_dirs=staging,
    ):
        if st.st_mtime > cutoff:
            why = f"modified within the last {int(min_age_s // 60)} min, may be live"
            report.skipped.append((path, why))
            continue
        report.found.append(path)
        report.bytes_found += st.st_size
    found_dirs: list[Path] = []
    for path in staging:
        # `os.walk` lists a symlink to a directory among the directories: like a
        # symlinked file, it is neither followed nor removed, nor reported.
        try:
            if not stat.S_ISDIR(path.lstat().st_mode):
                continue
        except OSError:
            continue
        why, size = _staging_dir_refusal(path, cutoff, min_age_s)
        if why is not None:
            report.skipped.append((path, why))
            continue
        found_dirs.append(path)
        report.found.append(path)
        report.bytes_found += size
    if apply:
        files = [p for p in report.found if p not in found_dirs]
        _unlink_confirmed(files, report.removed, report.failures)
        _rmtree_confirmed(found_dirs, report.removed, report.failures)
    return report


@dataclass
class OutlineFilesReport:
    """What `sweep_outline_files` found under one experiment's masks, and what became of it.

    ``found`` is what a dry run lists and ``--apply`` removes, counted per folder in
    ``per_dir``. ``orphans`` are outline files with no mask of the same stem beside
    them: named, never removed.
    """

    root: Path
    applied: bool = False
    found: list[Path] = field(default_factory=list)
    per_dir: dict[Path, int] = field(default_factory=dict)
    orphans: list[Path] = field(default_factory=list)
    #: Left on disk with the reason: a mask root reached through a symbolic link.
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    #: Folders in ``per_dir`` whose accessory_masks record hashed the outline files:
    #: it reads "inputs changed" once they are gone, until that stage runs again.
    accessory_dirs: list[Path] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)
    failures: list[tuple[Path, str]] = field(default_factory=list)
    bytes_found: int = 0


def _record_hashed_outline_files(folder: Path) -> bool:
    """Whether this folder's accessory_masks record was built from outline files."""
    record = read_job_manifest(folder, ACCESSORY_MANIFEST_NAME)
    return (
        record is not None
        and record.get("inputs_scope") == ACCESSORY_OUTLINE_FILE_SCOPE
    )


def sweep_outline_files(
    experiment_root: str | Path, *, apply: bool = False
) -> OutlineFilesReport:
    """Find, and with ``apply`` delete, the outline files an earlier version left.

    Segmentation wrote a ``<stem>_cp_outlines.tif`` beside every mask until
    2027-01-01; no stage writes or reads one now. Only under the
    experiment's ``Segmentation_masks/``, only a regular file of exactly that ending
    (`OUTLINE_FILE_SUFFIX`; never a legacy ``_outlines.jpeg``, which
    accessory_masks still reads), and only with ``<stem>_cp_masks.tif`` in the same
    folder: an outline file without its mask is listed in ``orphans`` and kept. No
    symbolic link is followed or removed, a mask root reached through one is left
    whole (`reached_through_link`), and a run's staging directory is not entered.
    The mask test reads the folder's one listing, with no extra round trip per
    file. A removal counts only once disk confirms it. The caller refuses ``apply``
    while a run holds the experiment's config.

    Args:
        experiment_root: The experiment's source directory, the parent of
            ``Segmentation_masks/``.
        apply: Remove what is found; ``False`` only lists it.
    """
    root = Path(experiment_root) / SEGMENTATION_DIR_NAME
    report = OutlineFilesReport(root=root, applied=apply)
    if not root.is_dir():
        return report
    linked = reached_through_link(root, root)
    if linked is not None:
        report.skipped.append((root, linked))
        return report
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in MACOS_DIRS_LEFT_ALONE and staging_dir_owner(d) is None
        ]
        outlines = sorted(n for n in filenames if n.endswith(OUTLINE_FILE_SUFFIX))
        if not outlines:
            continue
        names = set(filenames)
        folder = Path(dirpath)
        for name in outlines:
            path = folder / name
            try:
                st = path.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if name[: -len(OUTLINE_FILE_SUFFIX)] + MASK_SUFFIX not in names:
                report.orphans.append(path)
                continue
            report.found.append(path)
            report.per_dir[folder] = report.per_dir.get(folder, 0) + 1
            report.bytes_found += st.st_size
        if (
            folder in report.per_dir
            and ACCESSORY_MANIFEST_NAME in names
            and _record_hashed_outline_files(folder)
        ):
            report.accessory_dirs.append(folder)
    if apply:
        _unlink_confirmed(report.found, report.removed, report.failures)
    return report


@dataclass
class SupersededTrackingReport:
    """What `find_superseded_tracking` found under one tracking tree, and what became of it.

    ``found`` is what a dry run lists and ``--apply`` removes, each folder's size in
    ``sizes``; ``skipped`` the superseded folders left on disk with the reason.
    """

    root: Path
    applied: bool = False
    found: list[Path] = field(default_factory=list)
    sizes: dict[Path, int] = field(default_factory=dict)
    #: Superseded folders left on disk: the channel's whole-movie lineage is not
    #: built (the analyses still read them), reached through a symbolic link, or a
    #: raw name inside.
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)
    failures: list[tuple[Path, str]] = field(default_factory=list)
    bytes_found: int = 0


def whole_movie_lineage_refusal(channel_dir: Path) -> str | None:
    """Why this channel's whole-movie lineage is not built yet, or None when it is.

    Built means the root ``lineage/`` record marks the whole movie over the span
    the root tracking record names (`tracked_layout`), and lineage's job record,
    written last, is there with every output it lists ([INV-21]): a lineage killed
    part-way has the marker and no record. Until then the analyses still read
    the per-split folders, so they are not swept.

    Args:
        channel_dir: One channel's tracking directory, ``Tracking/PosNN/<Channel>/``.
    """
    tracked = tracked_layout(channel_dir, of="tracking")
    built = tracked_layout(channel_dir)
    if not built.whole_movie:
        return "the channel's whole-movie lineage is not built yet: run lineage"
    if built.span != tracked.span:
        lineage_span = "-".join(str(f) for f in built.span or ())
        tracked_span_ = "-".join(str(f) for f in tracked.span or ())
        return (
            f"lineage was built over frames {lineage_span}, tracking over "
            f"{tracked_span_}: run lineage"
        )
    root = split_lineage(channel_dir.parent, channel_dir.name, ROOT_SPLIT_TOKEN)
    if root is None:
        return "the channel's whole-movie lineage is not built yet: run lineage"
    why = manifest_contradicts_disk(
        root.lineage_dir,
        owns_dir=False,
        require_manifest=True,
    )
    return None if why is None else f"the channel's lineage is not complete ({why})"


def reached_through_link(root: Path, folder: Path) -> str | None:
    """Why ``folder`` may not be removed for being reached through a link, or None.

    Every path component from ``root`` (itself included) down to ``folder``
    (itself included) is checked with ``is_symlink``: a link anywhere on that
    path means a removal would land inside the link's target, which may be
    another experiment's tree. A folder not lexically under ``root``
    is refused too. The one rule both tracking sweeps apply, and
    segmentation's three mask removers: `friendchip cleanup`'s absent-channel
    sweep, rooted at ``Segmentation_masks/``, the Tiff root and
    ``Denoised_images/``, and the stage's own two.

    Args:
        root: The top folder the caller owns, as given: ``Tracking/``,
            ``Segmentation_masks/``, the Tiff root or ``Denoised_images/``. It is
            checked too; the components above are not.
        folder: The folder the caller would remove, spelled under ``root``.
    """
    try:
        parts = folder.relative_to(root).parts
    except ValueError:
        return f"not under {root}: neither followed nor removed"
    if ".." in parts:
        return f"not under {root}: neither followed nor removed"
    path = root
    for part in ("", *parts):  # "" is the root itself: path / "" is path
        path = path / part
        if path.is_symlink():
            return (
                f"reached through a symbolic link ({path}): neither followed "
                "nor removed"
            )
    return None


def find_superseded_tracking(tracking_root: str | Path) -> SupersededTrackingReport:
    """The per-split tracking folders a whole-movie tracking replaced. Read-only.

    Every position and channel folder on disk (`tracked_channel_dirs`); what is
    superseded is the split door's answer (`superseded_split_folders`, the folders
    lineage names and never builds). A folder is listed only once its channel's
    whole-movie lineage is built (`whole_movie_lineage_refusal`), and never when
    it is reached through a symbolic link anywhere from ``Tracking/`` down
    (`reached_through_link`) or holds a ``lif``/``nd2`` name part;
    those are in ``skipped`` with the reason. Sizes come from one lstat walk per
    folder.

    Args:
        tracking_root: The experiment's ``Tracking/`` directory.
    """
    tracking_root = Path(tracking_root)
    report = SupersededTrackingReport(root=tracking_root)
    for _pos, _channel, channel_dir in tracked_channel_dirs(tracking_root):
        folders = superseded_split_folders(channel_dir)
        if not folders:
            continue
        refusal = whole_movie_lineage_refusal(channel_dir)
        for folder in folders:
            linked = reached_through_link(tracking_root, folder)
            if linked is not None:
                report.skipped.append((folder, linked))
                continue
            if refusal is not None:
                report.skipped.append((folder, refusal))
                continue
            try:
                _newest, size, raw = _staging_tree(folder)
            except OSError as exc:
                report.skipped.append((folder, f"unreadable: {exc}"))
                continue
            if raw is not None:
                report.skipped.append((folder, f"holds a raw-acquisition name ({raw})"))
                continue
            report.found.append(folder)
            report.sizes[folder] = size
            report.bytes_found += size
    return report


def sweep_superseded_tracking(
    tracking_root: str | Path, *, apply: bool = False
) -> SupersededTrackingReport:
    """`find_superseded_tracking`, and with ``apply`` remove what it found.

    Each folder counts as removed only once disk confirms it gone
    (`_rmtree_confirmed`); a folder still there is a failure. The caller refuses
    ``apply`` while a run holds the experiment's config.

    Args:
        tracking_root: The experiment's ``Tracking/`` directory.
        apply: Remove what is found; ``False`` only lists it.
    """
    report = find_superseded_tracking(tracking_root)
    report.applied = apply
    if apply:
        _rmtree_confirmed(report.found, report.removed, report.failures)
    return report


@dataclass
class LeftOutCutReport(SupersededTrackingReport):
    """What `find_left_out_stale_cuts` found under one tracking tree.

    As `SupersededTrackingReport`, the folders being split cuts; ``reasons``
    holds, per folder found, why a stage refuses it (`stale_cut_reason`).
    """

    reasons: dict[Path, str] = field(default_factory=dict)


def find_left_out_stale_cuts(
    config: Any, tracking_root: str | Path
) -> LeftOutCutReport:
    """The stale split cuts of splits growth_analysis leaves out. Read-only.

    Every position and channel folder on disk (`tracked_channel_dirs`) whose
    tracking is laid out over the whole movie; its cuts on disk
    (`channel_lineages` with ``cuts`` and ``unfinished``) judged by the stages'
    own rule, `left_out_stale_cuts`: a cut is listed exactly when a stage that
    reads it refuses it with `left_out_cut_advice`. Only a folder directly
    under the channel's ``lineage/splits/`` is listed; a cut reached through a
    symbolic link anywhere from ``Tracking/`` down (`reached_through_link`)
    or holding a ``lif``/``nd2`` name part is in ``skipped`` with the reason.

    Args:
        config: The experiment config: the declared splits, their windows and
            ``growth_analysis.selected_splits``.
        tracking_root: The experiment's ``Tracking/`` directory.
    """
    tracking_root = Path(tracking_root)
    report = LeftOutCutReport(root=tracking_root)
    for _pos, channel, channel_dir in tracked_channel_dirs(tracking_root):
        if not tracked_layout(channel_dir).whole_movie:
            continue
        handles = channel_lineages(
            channel_dir.parent, channel, cuts=True, unfinished=True
        )
        for lin, reason in left_out_stale_cuts(config, handles):
            folder = lin.lineage_dir
            cuts_dir = folder.parent
            if (
                cuts_dir.name != SPLIT_CUTS_DIR_NAME
                or lin.stacks_dir is None
                or cuts_dir.parent != lin.stacks_dir
                or lin.stacks_dir.parent != channel_dir
            ):
                continue  # not a cut folder of this channel: not this sweep's
            linked = reached_through_link(tracking_root, folder)
            if linked is not None:
                report.skipped.append((folder, linked))
                continue
            try:
                _newest, size, raw = _staging_tree(folder)
            except OSError as exc:
                report.skipped.append((folder, f"unreadable: {exc}"))
                continue
            if raw is not None:
                report.skipped.append((folder, f"holds a raw-acquisition name ({raw})"))
                continue
            report.found.append(folder)
            report.sizes[folder] = size
            report.reasons[folder] = reason
            report.bytes_found += size
    return report


def sweep_left_out_stale_cuts(
    config: Any, tracking_root: str | Path, *, apply: bool = False
) -> LeftOutCutReport:
    """`find_left_out_stale_cuts`, and with ``apply`` remove what it found.

    Only the cut folders listed, each counted as removed once disk confirms it
    gone (`_rmtree_confirmed`); the ``splits/`` folder, the movie's own tables
    and every other cut stay. The caller refuses ``apply`` while a run holds
    the experiment's config.

    Args:
        config: The experiment config, as `find_left_out_stale_cuts` reads it.
        tracking_root: The experiment's ``Tracking/`` directory.
        apply: Remove what is found; ``False`` only lists it.
    """
    report = find_left_out_stale_cuts(config, tracking_root)
    report.applied = apply
    if apply:
        _rmtree_confirmed(report.found, report.removed, report.failures)
    return report


def find_stray(*, active_pids: set[int] | None = None) -> CleanupReport:
    """What an interrupted run has left ON DISK. Read-only.

    Directories only — see the module docstring for why no process is hunted.
    ``active_pids`` names processes a caller knows to be live work of its own; a
    frame dir belonging to one is reported rather than protected, because the
    caller is asking about a run it is deliberately cleaning up after.
    """
    report = CleanupReport()
    active_pids = set(active_pids or set())

    # A frame dir written by `friendchip_tempdir` carries its creator's PID, so
    # ownership is DECIDED: a live creator means a live render (never touched, at
    # any age), a dead one means an orphan (reaped, at any age). Age is the
    # fallback for a directory from before that marker existed — and it is the
    # wrong signal in both directions, which is why it is no longer the primary:
    # a render slower than the cutoff looks abandoned and deleting its frames
    # silently truncates the movie.
    cutoff = time.time() - FRAME_DIR_MIN_AGE_S
    for root in _temp_roots():
        if not root.is_dir():
            continue
        for pattern in FRAME_DIR_GLOBS:
            for d in sorted(root.glob(pattern)):
                if not d.is_dir() or d in report.frame_dirs or not _is_ours(d):
                    continue
                owner = _frame_dir_owner(d.name)
                if owner is not None:
                    if _alive(owner) and owner not in active_pids:
                        continue
                    report.frame_dirs.append(d)
                    continue
                try:
                    if d.stat().st_mtime > cutoff:
                        continue
                except OSError:
                    continue
                report.frame_dirs.append(d)

    report.freed_bytes = sum(_dir_size(d) for d in report.frame_dirs)
    return report


def cleanup(
    *, apply: bool = False, active_pids: set[int] | None = None
) -> CleanupReport:
    """Remove stray frame temp dirs. Dry-run unless ``apply``.

    Each candidate's removal is CONFIRMED against disk before it is reported as
    removed, and its size is only counted as reclaimed once it is gone.
    ``ignore_errors=True`` is deliberately not used: it suppresses exactly the
    errors the surrounding ``except OSError`` was written to see (a read-only
    parent, an EIO on a dying disk), so the report described the plan instead of
    the outcome. The scan, the ownership filter and the live-PID protection are
    unchanged — this only changes what is claimed afterwards.
    """
    report = find_stray(active_pids=active_pids)
    report.applied = apply
    if not apply or report.empty:
        return report

    reclaimed = 0
    for d in report.frame_dirs:
        before = _dir_size(d)
        error: str | None = None
        try:
            shutil.rmtree(d)
        except OSError as exc:
            error = str(exc)
        # Disk decides, not the call: rmtree raises on the FIRST error having
        # possibly deleted most of the tree, and a successful-looking call can
        # still race a co-tenant. Both questions are answered by looking.
        if d.exists():
            remaining = _dir_size(d)
            reclaimed += max(0, before - remaining)
            reason = error or "still present after removal"
            report.failures.append((d, reason))
            logger.warning("cleanup: could not remove %s: %s", d, reason)
            continue
        reclaimed += before
        report.removed.append(d)
    report.freed_bytes = reclaimed
    return report
