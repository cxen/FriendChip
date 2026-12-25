"""Thin rclone wrapper for the "Work locally" staging flow.

Derived trees live on local disk; the source image stays on the share, read once,
sequentially, never pre-copied. ``sync`` is never exposed and no code path builds
it: it would delete at the origin, source image included (see ``_run``).
``move_tree`` deletes at the SOURCE (the scratch copy) only, per file after its
copy succeeded; it inherits ``--update``, so a file the destination has newer is
skipped yet still removed. Pinned in ``pixi.toml``; :func:`available` gates use.
"""

from __future__ import annotations

import json
import logging
import shlex
import shutil
import subprocess
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("friendchip.rclone")

# Progress callback: (bytes_done, bytes_total, message). bytes_total is 0 until
# rclone has finished scanning, so a caller must treat 0 as "unknown", not "empty".
ProgressCallback = Callable[[int, int, str], None]

# Sequential big-file reads over SMB do not go faster with more streams, and a
# small-file tree goes MUCH faster with a few. 4 is the same ceiling bio2tiff's
# `_auto_pos_ceiling` settles on for a network share.
_NETWORK_TRANSFERS = 4


@dataclass
class RcloneResult:
    """How one rclone transfer ended: whether it succeeded, what it moved, and its
    errors.
    """

    ok: bool
    returncode: int
    bytes_transferred: int = 0
    files_transferred: int = 0
    errors: list[str] = field(default_factory=list)
    message: str = ""


def available() -> bool:
    """True when an rclone binary is on PATH."""
    return shutil.which("rclone") is not None


def version() -> str:
    """The first line of ``rclone version``, or an empty text when rclone is absent or
    does not answer.
    """
    if not available():
        return ""
    try:
        out = subprocess.run(
            ["rclone", "version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.splitlines()[0].strip() if out.stdout else ""


def free_bytes(path: Path) -> int:
    """Free bytes on the filesystem holding ``path`` (walking up to the first
    existing ancestor, so an as-yet-uncreated working directory can be checked).

    Args:
        path: Any path, existing or not. 0 is returned when the filesystem
            cannot be queried.
    """
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return 0


def _run(
    src: Path,
    dst: Path,
    *,
    include: Sequence[str] | None,
    progress_cb: ProgressCallback | None,
    dry_run: bool,
    extra: Iterable[str] = (),
    subcommand: str = "copy",
) -> RcloneResult:
    """Run an rclone transfer and stream its JSON stats to ``progress_cb``.

    ``subcommand`` is ``copy`` or ``move`` and nothing else — the guard below is
    what matters, because the forbidden one would delete at the DESTINATION, and
    the destination here is the directory holding the irreplaceable raw
    acquisition. ``move`` deletes at the source only. See the module docstring.
    """
    if subcommand not in ("copy", "move"):
        raise ValueError(
            f"refusing rclone subcommand {subcommand!r}: copy or move only"
        )
    if not available():
        return RcloneResult(False, 127, message="rclone is not installed")
    if not src.exists():
        return RcloneResult(False, 2, message=f"source does not exist: {src}")

    cmd = [
        "rclone",
        subcommand,
        str(src),
        str(dst),
        "--use-json-log",
        "--stats",
        "1s",
        "--stats-log-level",
        "NOTICE",
        "--transfers",
        str(_NETWORK_TRANSFERS),
        # Resume-friendly: skip anything already present with the same size+mtime,
        # so a re-run after a failed transfer moves only what is missing.
        "--update",
    ]
    for pattern in include or ():
        cmd += ["--include", pattern]
    if dry_run:
        cmd.append("--dry-run")
    cmd += list(extra)

    # shlex.join, not " ".join: a real path often has spaces in it ("Lab share",
    # "Scope A"), so the plain join produced a line that could not be pasted into
    # a shell to reproduce the transfer. The EXEC is
    # unaffected either way — `cmd` is a list and there is no shell — so this is a
    # logging fix, and quoting the list itself would corrupt the arguments.
    logger.info("rclone: %s", shlex.join(cmd))
    bytes_done = bytes_total = files = 0
    errors: list[str] = []
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, bufsize=1
        )
    except OSError as exc:
        return RcloneResult(False, 1, message=f"could not start rclone: {exc}")

    assert proc.stderr is not None
    # Closed explicitly below: the loop leaves the pipe open otherwise, which is a
    # ResourceWarning per transfer and an fd leak in a long-lived webapp process.
    for line in proc.stderr:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            # Non-JSON lines are rclone's own warnings; keep them for the report.
            if "ERROR" in line:
                errors.append(line)
            continue
        stats = rec.get("stats")
        if isinstance(stats, dict):
            bytes_done = int(stats.get("bytes", bytes_done) or 0)
            bytes_total = int(stats.get("totalBytes", bytes_total) or 0)
            files = int(stats.get("transfers", files) or 0)
            if progress_cb is not None:
                progress_cb(bytes_done, bytes_total, _fmt_stats(stats))
        elif rec.get("level") == "error":
            errors.append(str(rec.get("msg", "")).strip())
    proc.stderr.close()
    rc = proc.wait()
    ok = rc == 0
    return RcloneResult(
        ok=ok,
        returncode=rc,
        bytes_transferred=bytes_done,
        files_transferred=files,
        errors=errors[:20],
        message=(
            f"{'moved' if subcommand == 'move' else 'copied'} {files} file(s), "
            f"{_human(bytes_done)}"
            if ok
            else f"rclone exited {rc}"
        ),
    )


def _fmt_stats(stats: dict) -> str:
    done, total = int(stats.get("bytes", 0) or 0), int(stats.get("totalBytes", 0) or 0)
    speed = float(stats.get("speed", 0.0) or 0.0)
    eta = stats.get("eta")
    parts = [f"{_human(done)}/{_human(total)}" if total else _human(done)]
    if speed:
        parts.append(f"{_human(int(speed))}/s")
    if eta:
        parts.append(f"ETA {int(eta)}s")
    # `checks` is the only thing that MOVES during the scan phase, and over SMB on
    # a tree of thousands of small frames that phase runs for minutes with
    # totalBytes still 0 — so without it the line reads "0 B" for the whole of it
    # and the transfer looks dead. It also climbs through a re-run of an already
    # copied tree, where `--update` skips every file and no byte ever transfers.
    checks = int(stats.get("checks", 0) or 0)
    if not total and checks:
        # A bare "0 B" beside it says nothing the check count does not, and the
        # caller has already labelled the phase — so during a scan that has moved
        # nothing, the count IS the line.
        parts = parts[1:] if not done else parts
        parts.append(f"{checks} file(s) checked")
    return "  ".join(parts)


def _human(n: int) -> str:
    step = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if step < 1024 or unit == "TiB":
            return f"{step:.1f} {unit}" if unit != "B" else f"{int(step)} B"
        step /= 1024
    return f"{step:.1f} TiB"


def copy_tree(
    src: Path,
    dst: Path,
    *,
    include: Sequence[str] | None = None,
    progress_cb: ProgressCallback | None = None,
    dry_run: bool = False,
) -> RcloneResult:
    """Copy ``src`` into ``dst`` (additive; never deletes at the destination).

    Args:
        src: The directory to copy; a missing one returns a failed result.
        dst: The destination directory; a file already there and newer, or
            unchanged, is skipped (``--update``), so a re-run copies only what is
            missing or changed.
        include: rclone ``--include`` filter patterns, relative to ``src``; None
            or empty transfers the whole tree.
        progress_cb: Called as ``(bytes_done, bytes_total, message)`` on each
            rclone stats line; ``bytes_total`` is 0 while rclone is still
            scanning, meaning unknown. None reports nothing.
        dry_run: Pass ``--dry-run``: rclone reports what it would transfer and
            changes nothing.
    """
    return _run(src, dst, include=include, progress_cb=progress_cb, dry_run=dry_run)


def move_tree(
    src: Path,
    dst: Path,
    *,
    include: Sequence[str] | None = None,
    progress_cb: ProgressCallback | None = None,
    dry_run: bool = False,
) -> RcloneResult:
    """Copy ``src`` into ``dst``, then remove it from ``src``.

    Additive at the destination exactly like :func:`copy_tree` — the deletion is
    on the source side, and rclone performs it per file only after that file has
    copied and been checked at the destination.

    ``--delete-empty-src-dirs`` is where the versions differ, so do not read
    either behaviour as the contract: on **1.60.1** it removes the empty
    directories *under* ``src`` but NOT ``src`` itself — which is why the first
    version of this reported "still present after move" for every tree it had in
    fact emptied — while on **1.75.0** the root goes too (measured 2026-08-18,
    both). :func:`_remove_empty_tree` covers both: it treats an already-absent
    root as removed, and it deletes the husk only when the tree holds no files,
    because a leftover file means something did not transfer and that is a state
    to report rather than delete.

    Args:
        src: The directory to move. Each file is removed once it is at the destination,
            or was skipped there as newer, and then the empty tree.
        dst: The destination directory. A file there that is newer, or has the same size
            and mtime, is kept; its ``src`` copy is still removed.
        include: rclone ``--include`` filter patterns, relative to ``src``; None
            or empty transfers the whole tree.
        progress_cb: Called as ``(bytes_done, bytes_total, message)`` on each
            rclone stats line; ``bytes_total`` is 0 while rclone is still
            scanning, meaning unknown. None reports nothing.
        dry_run: Pass ``--dry-run``: rclone reports what it would transfer and
            changes nothing. Nothing is removed from ``src``.
    """
    result = _run(
        src,
        dst,
        include=include,
        progress_cb=progress_cb,
        dry_run=dry_run,
        subcommand="move",
        extra=("--delete-empty-src-dirs",),
    )
    if result.ok and not dry_run:
        _remove_empty_tree(src)
    return result


def _remove_empty_tree(root: Path) -> bool:
    """Delete ``root`` if it survives holding no files. True when it is gone.

    Deliberately file-count based, not ``rmdir``: rclone leaves a nest of empty
    directories, so the husk is rarely a single empty dir. Anything with a file
    still in it is left alone and reported by the caller.
    """
    try:
        if not root.exists():
            return True
        if any(p.is_file() for p in root.rglob("*")):
            return False
        shutil.rmtree(root)
        return True
    except OSError as exc:
        logger.warning("could not remove the emptied source tree %s: %s", root, exc)
        return False
