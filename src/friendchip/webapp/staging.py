"""The "Work locally" staging service behind the webapp's Experiment Directory tab.

The problem it solves is per-file latency, not bandwidth. The share reads at
~110 MB/s sequentially (near gigabit line rate), but lineage crawls at ~28 MB/s
because it opens thousands of small frames. So the derived trees belong on local
disk while the one big sequential read stays on the network.

Two operations, in the order a user meets them:

``prepare``  Point the experiment at a local working directory. Copies only the
             SMALL descriptors an experiment needs to start (sample sheet, an
             existing config, dose table), sets ``paths.source_directory`` to the
             working directory and ``paths.origin_directory`` to where it came
             from. The raw ``.lif``/``.nd2`` is deliberately left where it is —
             see ``friendchip.rclone`` for the measurements.

``push_back`` Copy results from the working directory back to the origin. Default
             selection is the analysis outputs, which are megabytes; the heavy
             derived trees are opt-in because they are regenerable and large
             (102 GB of ``Tiff/`` on the measured experiment).

Never ``sync``, only ``copy`` — the destination is the directory holding the
irreplaceable raw acquisition. ``friendchip.rclone`` enforces that.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from friendchip import rclone
from friendchip.config.adapters import working_directory
from friendchip.config.store import (
    DEFAULT_CONFIG_FILENAME,
    apply_config_patch,
    default_config,
    load_config,
    save_config,
)
from friendchip.ui.console import log_info, log_warning

# Small per-experiment descriptors copied to the working directory by `prepare`.
# Everything else is either huge (the raw image) or produced by the pipeline.
_DESCRIPTOR_PATTERNS = (
    "Metadata.txt", "samples.csv", "strains.csv", "cm_concentrations.csv",
)

# The config is a descriptor too, but it is the ONE the working directory may
# already own — so it is copied separately, and only to SEED a fresh working
# directory. See `prepare`.
_CONFIG_PATTERN = DEFAULT_CONFIG_FILENAME

# What `push_back` offers, and whether it is on by default. The rule is "on by
# default iff it cannot be regenerated from the raw image".
PUSH_BACK_SETS: dict[str, dict[str, Any]] = {
    "analysis": {
        "label": "Analysis results",
        "paths": ("Growth_rates_analysis",),
        "default": True,
        "note": "Every table and figure. Megabytes.",
    },
    "tracking": {
        "label": "Tracking + lineage tables",
        "paths": ("Tracking",),
        "default": True,
        "note": "Per-cell data the analyses read. Tens of GB.",
    },
    "masks": {
        "label": "Segmentation masks",
        "paths": ("Segmentation_masks",),
        "default": False,
        "note": "Regenerable by re-running segmentation.",
    },
    # Its one tree is the experiment's TIFF root, `paths.tiff_directory`, resolved
    # per call by `_tree_paths`: never a spelled name here.
    "tiff": {
        "label": "Exported TIFFs",
        "paths": (),
        "tiff_root": True,
        "default": False,
        "note": "Regenerable from the raw image in minutes. ~100 GB.",
    },
    "movies": {
        "label": "Movies",
        "paths": ("Movies",),
        "default": False,
        "note": "Regenerable, but slow to re-render.",
    },
    # Kilobytes, and what makes `friendchip status` answer at the origin (a staged
    # stage writes its logs/report under the working directory). Reporting only:
    # [INV-21] forbids a runner reading these to decide work, so copying them back
    # cannot make a stage skip.
    "logs": {
        "label": "Stage logs",
        "paths": ("Logs",),
        "default": True,
        "note": "Per-stage run logs. Megabytes.",
    },
    "reports": {
        "label": "Stage reports and notification state",
        "paths": (".friendchip",),
        "default": True,
        "note": (
            "What `friendchip status` reads, plus the notification caches and the "
            "movie outbox. Kilobytes."
        ),
    },
}


def resolve_working_directory(chosen: Path, origin: Path) -> Path:
    """The directory actually staged into: ``chosen / <experiment name>``.

    What a user types is a PARENT — "put it on the local disk", "put it in my
    home" — not a per-experiment directory. Taking it literally is how staging
    came to fill ``$HOME`` directly on 2026-08-07: the pipeline writes ``Tiff/``,
    ``Segmentation_masks/`` and ``friendchip_config.json`` at the top level of
    whatever it is given, so a shared parent is never the right destination and a
    second experiment staged to the same parent would collide with the first.

    Appending the origin's own basename also keeps the experiment IDENTIFIABLE:
    `growth_database` reads `date`/`strain_condition` out of the path, and a
    working directory called `work` names nothing.

    Idempotent — a path that already ends in the experiment name is returned
    unchanged, so re-staging does not nest `<experiment>/<experiment>`.

    Args:
        chosen: The directory the user typed, a parent (``~`` is expanded).
        origin: The experiment's origin directory; only its name is used.
    """
    chosen = Path(chosen).expanduser()
    name = Path(origin).expanduser().name
    if not name or chosen.name == name:
        return chosen
    return chosen / name


def reject_working_directory(work_dir: Path, origin: Path) -> str | None:
    """Why ``work_dir`` must not be staged into, or ``None`` if it is fine.

    Runs on the RESOLVED directory (:func:`resolve_working_directory`), so the
    common mistakes it used to catch — the home directory, a shared parent — now
    resolve to a per-experiment subdirectory of themselves and are simply fine.
    What is left is structural and unfixable by appending a name.

    Reports rather than decides everywhere else — a tight disk is a warning
    (see :func:`preflight`); only these cases are refused.

    Args:
        work_dir: The resolved working directory to check.
        origin: The experiment's origin directory.
    """
    work = Path(work_dir).expanduser().resolve()
    orig = Path(origin).expanduser().resolve()

    if work == orig:
        return "Working directory is the experiment directory — nothing to stage."
    if work == Path(work.anchor):
        return f"{work} is a filesystem root. Choose a directory on a local disk."
    if orig in work.parents:
        return (
            f"Working directory {work} is inside the experiment directory {orig}. "
            "Outputs would be written back into the origin, which is what staging exists to avoid."
        )
    if work in orig.parents:
        return (
            f"Working directory {work} contains the experiment directory {orig}. "
            "Copying results back would copy a tree into its own ancestor."
        )
    return _reject_foreign_working_config(work, orig)


def _reject_foreign_working_config(work: Path, orig: Path) -> str | None:
    """Refuse a working directory whose config belongs to ANOTHER origin.

    The working directory is ``<parent>/<origin basename>``, so two pairs (or two
    microscopes) with the same date resolve to the same place, and an existing
    working config is kept as authoritative — with its ROIs and outputs then
    re-labelled as the second origin's. Re-staging the SAME
    origin stays idempotent; any other recorded owner, or none, is refused.
    """
    path = config_path_for(work)
    if not path.exists():
        return None
    try:
        recorded = str(((load_config(path) or {}).get("paths") or {}).get(
            "origin_directory"
        ) or "").strip()
    except (OSError, ValueError) as exc:
        return f"{path} exists but cannot be read ({exc}); choose another directory."
    if not recorded:
        return (
            f"{work} already holds an experiment config that was not staged from "
            f"{orig}. Choose another parent directory."
        )
    if Path(recorded).expanduser().resolve() != orig:
        return (
            f"{work} is already the working directory of {recorded}, a different "
            f"experiment with the same folder name. Choose another parent directory "
            f"for {orig}."
        )
    return None


def _tree_paths(
    key: str, work_dir: Path, config: Mapping[str, Any] | None, *, warn: bool = True
) -> tuple[str, ...]:
    """The working-directory-relative trees one ``PUSH_BACK_SETS`` entry copies.

    The TIFF entry resolves the working config's `paths.tiff_directory` through
    `_tiff_root`. Only a root strictly INSIDE the working directory is a tree to
    copy back: an absolute root elsewhere was never staged, and `work_dir / rel`
    and `origin / rel` would name the same directory, which Finish would then
    move onto itself. Such a root is skipped by name, never guessed.

    Args:
        key: A ``PUSH_BACK_SETS`` key.
        work_dir: The working directory the trees are copied from.
        config: The working config; ``None`` takes the default TIFF root.
        warn: Say so when the TIFF root is skipped (the copy plan); the
            leftover listing asks quietly.
    """
    spec = PUSH_BACK_SETS[key]
    if not spec.get("tiff_root"):
        return tuple(spec["paths"])
    from friendchip.runners._helpers import _tiff_root

    root = _tiff_root(config or {}, work_dir)
    try:
        rel = root.resolve().relative_to(work_dir.resolve())
    except (OSError, ValueError):
        rel = None
    if rel is None or not rel.parts:
        if not warn:
            return ()
        log_warning(
            "staging",
            f"skipping the TIFF root {root} — it is not inside {work_dir}, "
            "so it was never staged and there is nothing to copy back",
        )
        return ()
    return (rel.as_posix(),)


def push_back_options() -> list[dict[str, Any]]:
    """The copy-back menu, for the UI to render."""
    return [
        {"key": k, "label": v["label"], "default": v["default"], "note": v["note"]}
        for k, v in PUSH_BACK_SETS.items()
    ]


def preflight(origin: Path, work_dir: Path) -> dict[str, Any]:
    """Can this experiment be staged into ``work_dir``?

    Reports rather than decides: the estimate is the raw image size times a
    derived-data multiplier, and a user who knows their data may reasonably
    proceed on a tight margin. Only a MISSING rclone, a non-existent origin or a
    working directory `reject_working_directory` refuses is fatal.

    Args:
        origin: The experiment's origin directory, where the raw ``.lif`` /
            ``.nd2`` files (or the images of a ``.tiffset``) are sized.
        work_dir: The directory the user chose, a parent; resolved first with
            ``resolve_working_directory``.
    """
    work_dir = resolve_working_directory(work_dir, origin)
    problems: list[str] = []
    warnings: list[str] = []
    if not rclone.available():
        problems.append("rclone is not installed (apt install rclone).")
    if not origin.is_dir():
        problems.append(f"Origin directory does not exist: {origin}")
    refusal = reject_working_directory(work_dir, origin)
    if refusal:
        problems.append(refusal)

    image_bytes = 0
    if origin.is_dir():
        from friendchip.io.discovery import (
            TIFF_SET_SUFFIX,
            iter_microscopy_files,
            no_raw_files_message,
        )
        from friendchip.io.tiff_set import tiff_set_bytes

        for path in iter_microscopy_files(origin):
            image_bytes += (
                tiff_set_bytes(path)
                if path.suffix.lower() == TIFF_SET_SUFFIX
                else path.stat().st_size
            )
        if image_bytes == 0:
            warnings.append(f"{no_raw_files_message(origin)}.")

    # Measured on the 2026-04-23 experiment: a 101 GiB .lif produced 102 GB Tiff + 32 GB masks +
    # 35 GB tracking = 169 GB, i.e. ~1.7x the raw image. Rounded up for headroom.
    estimated_need = int(image_bytes * 1.8)
    free = rclone.free_bytes(work_dir)
    if estimated_need and free and free < estimated_need:
        warnings.append(
            f"Working disk has {rclone._human(free)} free; this experiment is "
            f"likely to need about {rclone._human(estimated_need)} "
            f"({rclone._human(image_bytes)} raw image x ~1.8 for derived data). "
            "Segmentation or tracking may run out of space part-way."
        )
    return {
        "ok": not problems,
        "problems": problems,
        "warnings": warnings,
        # What the user typed is a parent; this is where it will actually go.
        "workingDirectory": str(work_dir),
        # Returned so the UI can render both paths as code rather than guessing
        # where one ends — an experiment path may contain spaces.
        "originDirectory": str(origin),
        "imageBytes": image_bytes,
        "estimatedNeedBytes": estimated_need,
        "freeBytes": free,
        "rclone": rclone.version(),
    }


def prepare(work_dir: Path, origin: Path, *, breadcrumb: bool = True) -> dict[str, Any]:
    """Copy the small descriptors and return the config patch that stages it.

    Returns the patch rather than saving: the caller owns the config write, so
    [INV-02]'s guard still sees a single well-formed save.

    Args:
        work_dir: The working directory, or the parent the user chose (resolved
            with ``resolve_working_directory`` either way); created if absent.
        origin: The experiment's origin directory, copied from and given a
            breadcrumb naming the working directory.
        breadcrumb: Write the origin's breadcrumb after the copy. The webapp
            passes False and writes it with :func:`record_working_directory`
            only once the working config is saved, so a refused move leaves
            the origin naming no working directory.
    """
    # Idempotent, so this is a no-op when the caller already resolved (the
    # blueprint does, to guard the real destination) and a safety net when it
    # did not.
    work_dir = resolve_working_directory(work_dir, origin)
    refusal = reject_working_directory(work_dir, origin)
    if refusal:
        return {"ok": False, "message": refusal, "errors": []}
    work_dir.mkdir(parents=True, exist_ok=True)
    patterns = list(_DESCRIPTOR_PATTERNS)
    # Copy the config ONLY to seed a fresh working directory; an existing one is
    # authoritative (crop/stab rects, scan, factor bindings). rclone `--update`
    # made an unconditional copy a trap: opening the webapp on the ORIGIN rewrites
    # its config NEWER, and the next `prepare` overwrote the working one with it.
    if not config_path_for(work_dir).exists():
        patterns.append(_CONFIG_PATTERN)
    result = rclone.copy_tree(origin, work_dir, include=patterns)
    if not result.ok:
        return {"ok": False, "message": result.message, "errors": result.errors}
    log_info(
        "staging",
        f"Prepared working directory {work_dir} "
        f"({result.files_transferred} descriptor file(s) copied from {origin}).",
    )
    # AFTER the copy, never before: the descriptors include the config itself, so
    # writing the breadcrumb first would copy it into the working config and give
    # that config both staging keys at once.
    if breadcrumb:
        record_working_directory(origin, work_dir)
    return {
        "ok": True,
        "message": (
            f"Working directory ready. The raw image stays at {origin} and is read "
            "from there; everything FriendChip writes now goes to the working directory."
        ),
        "patch": {"paths": {
            "source_directory": str(work_dir),
            "origin_directory": str(origin),
        }},
        "filesCopied": result.files_transferred,
    }


@dataclass(frozen=True)
class TreeProgress:
    """Which tree of how many a copy-back has reached.

    A copy-back runs one rclone process PER TREE, so ``bytes``/``totalBytes``
    restart from zero at every one — and stay at 0 for the whole of that tree's
    scan, which over SMB on ``Tiff/`` is minutes. Reported on their own that is a
    progress bar returning to 0% up to six times in a single Finish, which is
    indistinguishable from a stalled transfer. The position is what makes each
    restart legible as progress, so it is published alongside the byte counter.

    ``bytes_done`` is what the EARLIER trees transferred, so the display has one
    number that only ever grows.
    """

    index: int          # 1-based, over the trees that actually exist
    count: int
    path: str           # the tree, relative to the working directory
    bytes_done: int     # transferred by the trees before this one


TreeCallback = Callable[[TreeProgress], None]


def _holds_files(path: Path) -> bool:
    """True when ``path`` still contains at least one file.

    An emptied tree can survive as a directory husk, so presence of the directory
    says nothing about whether its contents were moved.
    """
    try:
        return path.exists() and any(p.is_file() for p in path.rglob("*"))
    except OSError:
        return False


def _reroot_outbox(
    work_dir: Path, origin: Path, copied: list[str], *, finishing: bool
) -> None:
    """Point the origin's queued movie outbox at the movies just copied there.

    An outbox record names each movie by its working-directory path, so after
    Finish a send at the origin found every movie gone, even the ones copied
    back. Only the origin's copy of the outbox is rewritten, and only
    for movies inside a tree this call copied; one left in the working
    directory is named, never guessed at.

    Args:
        work_dir: The working directory the trees came from.
        origin: The experiment's origin directory, copied into.
        copied: The working-directory-relative trees that transferred.
        finishing: Finish, not a mid-run copy-back: only then is a movie left
            in the working directory worth a warning.
    """
    from friendchip.notify import outbox

    report = outbox.reroot_records(outbox.outbox_dir_at(origin), work_dir, origin, copied)
    if report.rerooted:
        log_info(
            "staging",
            f"Re-pointed {report.rerooted} queued movie(s) in the notification "
            f"outbox at {origin}",
        )
    if report.left and finishing:
        log_warning(
            "staging",
            f"{len(report.left)} queued movie(s) in the notification outbox still "
            f"name the working directory (not copied back): {', '.join(report.left)}"
            " — send them with `friendchip notify send` or copy them back before "
            "deleting the working directory",
        )
    for name in report.failed:
        log_warning("staging", f"could not re-point the outbox record {name}")


_OUTBOX_TREE = ".friendchip"


def _outbox_signatures(work_dir: Path) -> dict[str, tuple[str, tuple[str, ...]]] | None:
    """The working outbox's records, read before a copy-back moves them; None on error."""
    from friendchip.notify import outbox

    try:
        return outbox.record_signatures(outbox.outbox_dir_at(work_dir), work_dir)
    except Exception as exc:  # noqa: BLE001 - besteffort: the copy-back must not fail on it
        log_warning("staging", f"could not read the notification outbox in {work_dir}: {exc}")
        return None


def _drop_superseded_outbox(
    work_dir: Path,
    origin: Path,
    signatures: dict[str, tuple[str, tuple[str, ...]]],
) -> None:
    """Drop origin outbox records the working directory has since replaced.

    rclone never deletes at the origin, so a queued record carried home by
    an earlier copy-back and then replaced in the working directory (a re-render
    before any send) stayed at the origin beside its replacement, and a send
    there posted the album twice. Only an unsent record queued in the
    working directory whose replacement this call carries is dropped
    (``outbox.drop_superseded_records``); each drop is logged.

    Args:
        work_dir: The working directory the trees came from.
        origin: The experiment's origin directory, copied into.
        signatures: The working outbox's records, read before the transfer.
    """
    from friendchip.notify import outbox

    try:
        report = outbox.drop_superseded_records(
            outbox.outbox_dir_at(origin), work_dir, origin, signatures
        )
    except Exception as exc:  # noqa: BLE001 - besteffort: the copy-back must not fail on it
        log_warning("staging", f"could not check the notification outbox at {origin}: {exc}")
        return
    for name in report.dropped:
        log_info(
            "staging",
            f"Dropped the outbox record {name} at {origin}: the working directory "
            "replaced it before it was sent",
        )
    for name in report.failed:
        log_warning("staging", f"could not drop the superseded outbox record {name}")


def _warn_duplicate_outbox(origin: Path, groups: list[list[Any]], why: str) -> None:
    """Warn about pending origin outbox records that would post the same album.

    Args:
        origin: The experiment's origin directory, copied into.
        groups: ``outbox.duplicate_pending_records``' groups still on disk.
        why: Why nothing more was removed, ending the sentence "Nothing was
            removed: ...".
    """
    for group in groups:
        files = ", ".join(str(rec.path) for rec in group)
        log_warning(
            "staging",
            f"{len(group)} pending records in the notification outbox at {origin} "
            f"queue the same {group[0].kind} movies, so `friendchip notify send` there "
            f"would post the album {len(group)} times: {files}. Nothing was removed: "
            f"{why}. `friendchip notify send --list` shows them. To keep one by hand, "
            "delete each other's <key>.json, its <key>.state.json and its <key>/ "
            "directory before sending",
        )


def _dedupe_outbox(work_dir: Path, origin: Path, *, finishing: bool) -> None:
    """Keep one of the pending origin outbox records that would post the same album.

    A record queued at the origin and one queued in the working directory over
    the same movies are both pending at the origin once the copy-back carries
    the working outbox home, so a send there would post the album twice. At Finish, once the working outbox has moved home, one is kept:
    the record with send progress, else the newest
    (``outbox.dedupe_pending_records``); each drop is logged. While the
    working directory still holds outbox records (a mid-run copy-back, a Finish
    that did not move the outbox) nothing is removed, because the next copy-back
    would carry a dropped record home again and it would be sent once the kept
    one is done: each group is named with the files to delete to keep one.

    Args:
        work_dir: The working directory the trees came from.
        origin: The experiment's origin directory, copied into.
        finishing: Finish, not a mid-run copy-back.
    """
    from friendchip.notify import outbox

    at_origin = outbox.outbox_dir_at(origin)
    roots = [origin, work_dir]
    try:
        if not finishing or outbox.holds_records(outbox.outbox_dir_at(work_dir)):
            _warn_duplicate_outbox(
                origin, outbox.duplicate_pending_records(at_origin, roots),
                "the working directory still holds outbox records, which the next "
                "copy-back would carry home again; Finish working locally with "
                "*Stage reports and notification state* selected keeps one",
            )
            return
        report = outbox.dedupe_pending_records(at_origin, roots)
    except Exception as exc:  # noqa: BLE001 - besteffort: the copy-back must not fail on it
        log_warning("staging", f"could not check the notification outbox at {origin}: {exc}")
        return
    for kept, dropped in report.kept:
        log_info(
            "staging",
            f"Dropped the outbox record(s) {', '.join(dropped)} at {origin}: {kept} "
            "queues the same movies and is kept (the one with send progress, else "
            "the newest)",
        )
    for name in report.failed:
        log_warning("staging", f"could not drop the duplicate outbox record {name}")
    _warn_duplicate_outbox(
        origin, report.held,
        "a `friendchip notify send` holds this outbox, or its lock could not be taken"
        if report.sender_busy
        else "each of these is part-way sent or could not be removed",
    )


def push_back(
    work_dir: Path,
    origin: Path,
    selected: list[str],
    *,
    progress_cb: rclone.ProgressCallback | None = None,
    tree_cb: TreeCallback | None = None,
    dry_run: bool = False,
    clear_source: bool = False,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Copy the selected result trees from the working directory to the origin.

    ``clear_source`` additionally REMOVES each tree from the working directory
    once it has copied — the scratch disk is the point of staging, and "Finish
    working locally" used to end by telling the user to clear ~169 GB by hand.

    It defaults to False and must stay that way: plain "Copy results back" is the
    MID-RUN action, and deleting the local trees under a running pipeline would
    destroy the very data the next stage reads. Only the finish path passes True.

    Only trees that actually copied are cleared, and only the SELECTED ones — an
    unselected tree was never copied anywhere, so removing it would be data loss
    with no destination. What survives is reported in ``remaining``.

    ``tree_cb`` is called once per tree, before its transfer starts, with a
    :class:`TreeProgress`. See that class for why a byte counter alone cannot
    describe this operation.

    Args:
        work_dir: The working directory holding the results.
        origin: The experiment's origin directory, copied into.
        selected: Keys of ``PUSH_BACK_SETS`` (``analysis``, ``tracking``,
            ``masks``, ``tiff``, ``movies``, ``logs``, ``reports``); an unknown
            key or an empty list is refused. A tree that is absent locally is
            skipped.
        progress_cb: Passed to each rclone transfer (see ``copy_tree``).
        tree_cb: Called with a ``TreeProgress`` before each tree's transfer.
        dry_run: Run rclone with ``--dry-run``; nothing is copied or cleared.
        clear_source: Move instead of copy, removing each tree from the working
            directory once it has transferred. The finish path only.
        config: The working config, whose `paths.tiff_directory` names the
            TIFF tree (`_tree_paths`); ``None`` takes the default.
    """
    unknown = [k for k in selected if k not in PUSH_BACK_SETS]
    if unknown:
        return {"ok": False, "message": f"unknown selection: {', '.join(unknown)}"}
    if not selected:
        return {"ok": False, "message": "nothing selected to copy back"}

    # Resolved up front, because the DISPLAY needs to know how many trees there
    # are before the first one starts — "1 of 4" is only honest if the count is
    # final. An absent tree is skipped here rather than in the loop so it never
    # enters the count: a plan padded with trees that will not transfer makes the
    # position jump from "2 of 6" straight to done.
    plan: list[str] = []
    for key in selected:
        for rel in _tree_paths(key, work_dir, config):
            if (work_dir / rel).exists():
                plan.append(rel)
            else:
                # Not an error: a stage may legitimately not have run.
                log_warning("staging", f"skipping {rel} — not present in {work_dir}")

    # Read BEFORE the loop: a move empties the working outbox.
    signatures = (
        _outbox_signatures(work_dir) if _OUTBOX_TREE in plan and not dry_run else None
    )
    copied, failures, total_bytes, total_files = [], [], 0, 0
    for index, rel in enumerate(plan, start=1):
        src, dst = work_dir / rel, origin / rel
        if tree_cb is not None:
            tree_cb(TreeProgress(index=index, count=len(plan), path=rel,
                                 bytes_done=total_bytes))
        verb = "Moving" if clear_source else "Copying"
        log_info("staging", f"{verb} {rel} ({index} of {len(plan)}) -> {origin}")
        transfer = rclone.move_tree if clear_source else rclone.copy_tree
        res = transfer(src, dst, progress_cb=progress_cb, dry_run=dry_run)
        if res.ok:
            copied.append(rel)
            total_bytes += res.bytes_transferred
            total_files += res.files_transferred
            if clear_source and not dry_run and _holds_files(src):
                # FILES, not the directory: rclone's --delete-empty-src-dirs
                # leaves the root husk behind even on a complete move, so
                # testing `src.exists()` here warned about every tree it had
                # just successfully emptied. `move_tree` removes the husk; a
                # file still here means something genuinely did not transfer.
                log_warning(
                    "staging",
                    f"{rel} still holds files in {work_dir} after move — not cleared",
                )
        else:
            failures.append({"path": rel, "message": res.message, "errors": res.errors})
    ok = not failures
    if signatures is not None and _OUTBOX_TREE in copied:
        _drop_superseded_outbox(work_dir, origin, signatures)
    if copied and not dry_run:
        _reroot_outbox(work_dir, origin, copied, finishing=clear_source)
        _dedupe_outbox(work_dir, origin, finishing=clear_source)

    # Everything still occupying the working directory, so the message can name it
    # instead of leaving the user to discover a 100 GB Tiff/ tree themselves.
    remaining = sorted({
        rel
        for key in PUSH_BACK_SETS
        for rel in _tree_paths(key, work_dir, config, warn=False)
        if _holds_files(work_dir / rel)
    })
    moved = " and cleared from the working directory" if clear_source else ""
    return {
        "ok": ok,
        "copied": copied,
        "failures": failures,
        "bytes": total_bytes,
        "files": total_files,
        "remaining": remaining,
        "message": (
            f"Copied {total_files} file(s), {rclone._human(total_bytes)} "
            f"back to {origin}{moved}"
            if ok else f"{len(failures)} tree(s) failed to copy"
        ),
    }


def config_path_for(directory: Path) -> Path:
    return Path(directory) / DEFAULT_CONFIG_FILENAME


def _load_config_at(directory: Path) -> dict[str, Any]:
    """The config on disk in ``directory``, default-filled — never the live one.

    Reads rather than reuses ``state.config`` on purpose: the whole point of the
    breadcrumb is to write into the config the webapp is NOT currently holding.
    """
    path = config_path_for(directory)
    data = load_config(path) if path.exists() else None
    base = default_config(directory)
    return apply_config_patch(base, data) if data else base


def write_origin_breadcrumb(origin: Path, work_dir: Path) -> Path:
    """Record in the ORIGIN's own config that the work moved to ``work_dir``.

    Without this the origin is indistinguishable from an experiment that was
    never started: no ``Tiff/``, no crop rectangles, no stage reports, and
    nothing anywhere saying why. Pointing the webapp at it then silently
    presented the stale twin of a staged experiment, which is how settings came
    to look like they had been lost.

    ``source_directory`` is forced to the origin in the same patch. It is what
    the file already claims, and [INV-02]'s guard checks the config against its
    own ``source_directory`` — so writing the breadcrumb without it would refuse
    on any config copied in from another machine.

    Args:
        origin: The experiment's origin directory; its
            ``friendchip_config.json`` is loaded, patched and saved.
        work_dir: The working directory recorded as
            ``paths.working_directory``.
    """
    origin = Path(origin)
    config = apply_config_patch(
        _load_config_at(origin),
        {
            "paths": {
                "source_directory": str(origin),
                "origin_directory": "",
                "working_directory": str(work_dir),
            },
            "experiment": {"source_directory": str(origin)},
        },
    )
    path = config_path_for(origin)
    save_config(path, config)
    return path


def record_working_directory(origin: Path, work_dir: Path) -> None:
    """Write the origin's breadcrumb, warning rather than failing when it cannot.

    A read-only or unreachable origin must not fail the staging it is only
    annotating: the working copy is already usable.

    Args:
        origin: The experiment's origin directory.
        work_dir: The working directory the breadcrumb names.
    """
    try:
        write_origin_breadcrumb(origin, work_dir)
    except OSError as exc:
        log_warning("staging", f"could not record the working directory at {origin}: {exc}")


def return_config_to_origin(
    work_config: Mapping[str, Any], origin: Path, work_dir: Path
) -> Path:
    """Write the working config back to the origin as an UNSTAGED config.

    The counterpart to :func:`write_origin_breadcrumb`, and the reason copy-back
    alone was never enough: every config edit made while staged — the Bio2TIFF
    scan, the hand-picked crop/stab ROIs, channel selection, factor bindings —
    lands at ``<working dir>/friendchip_config.json`` and nothing brought it
    home, so deleting the scratch directory destroyed work that cannot be
    regenerated.

    Not a file copy: the working config names the scratch directory as its
    ``source_directory``, so copying it verbatim would leave the origin holding a
    config pointing at a directory that may no longer exist — and [INV-02] would
    refuse the write anyway. Both staging keys are cleared, because after this
    the experiment is not staged.

    Args:
        work_config: The working copy's config (copied, not modified).
        origin: The experiment's origin directory; the config is saved to its
            ``friendchip_config.json``, replacing the breadcrumb config there.
        work_dir: The working directory, named in the log line only.
    """
    origin = Path(origin)
    config = apply_config_patch(
        dict(work_config),
        {
            "paths": {
                "source_directory": str(origin),
                "origin_directory": "",
                "working_directory": "",
            },
            "experiment": {"source_directory": str(origin)},
        },
    )
    path = config_path_for(origin)
    save_config(path, config)
    log_info("staging", f"Returned the experiment config to {origin} (was staged in {work_dir}).")
    return path


def staged_elsewhere(config: Mapping[str, Any]) -> str:
    """The working directory this (origin) config points at, if any.

    Only ever non-empty on an ORIGIN config, and only while it is staged — so a
    caller can treat it as "you are looking at the wrong copy of this
    experiment" without also having to ask whether the current config is staged.

    Args:
        config: An experiment config; its ``paths`` staging keys are read.
    """
    if is_staged(config):
        return ""
    return working_directory(config)


def is_staged(config: Mapping[str, Any]) -> bool:
    from friendchip.config.adapters import origin_directory
    return bool(origin_directory(config))
