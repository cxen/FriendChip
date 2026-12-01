"""The on-disk notification outbox: movies a stage queued, waiting for the sender.

A stage never uploads a movie. Twenty raw movies are ~0.4 GB, and an upload in
the stage would hold the stage (and the shared box's next stage) for minutes on a
network that may be slow or down. So ``notify_stage_result`` only writes a
**record** here, atomically, and returns; ``friendchip notify send`` (by hand,
``--watch`` in its own tab, or ``friendchip batch`` after each experiment) does
the uploads.

Two files per album key, both under ``<experiment>/.friendchip/notify_outbox/``:

* ``<key>.json`` — the RECORD: what to send (the stage's text, the movie paths
  and their labels). Written once by the stage; only a copy carried home from
  a local working copy is changed, its movie paths re-pointed (``reroot_records``).
* ``<key>.state.json`` — the sender's STATE: the chat it sent to, the album
  message ids, and one status per item. Written after every confirmed call, so
  a killed sender resumes with what is missing and sends nothing twice.

Neither file holds a credential: the token and chat id come from the
environment at send time (the state keeps the chat id only to notice that the
chat changed, as ``telegram_topic.json`` does).

Stdlib only, like the rest of ``friendchip.notify`` at import: ``batch`` and
``status`` read it on machines where numpy cannot be imported.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import time
from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ._common import _resolve_source_dir

log = logging.getLogger(__name__)

OUTBOX_DIRNAME = "notify_outbox"
RECORD_SCHEMA = "friendchip.notify_outbox/1"

#: Item statuses. ``pending`` is the only one the sender acts on; every other is
#: final, and is what ``--list`` and the album caption report.
PENDING = "pending"
SENT = "sent"  # the placeholder was swapped for the movie in the album
REPLY = "reply"  # the swap was refused; the movie went as a reply to the album
PATH_ONLY = "path"  # too large to upload even shrunk; the caption names the path
MISSING = "missing"  # the file was gone by the time the sender reached it
REFUSED = "refused"  # Telegram refused the swap AND the reply; the reason is kept

#: The kinds of movie one record can hold. ``raw`` is the movies side tool's
#: ``Movies/PosNN_<range>.mp4``, the only kind queued automatically (user,
#: 2026-11-15); the other two are queued on demand (``notify send --position``).
KINDS = ("raw", "growth", "interface")

#: A movie's position: ``PosNN`` or a chamber's ``PosNN-kk``.
_POS_RE = re.compile(r"^(Pos\d+(?:-\d+)?)", re.IGNORECASE)


def outbox_dir(config: Mapping[str, Any]) -> Path | None:
    """``<experiment>/.friendchip/notify_outbox``, or None without a source directory.

    Args:
        config: The experiment config; its source directory locates the outbox.
    """
    source = _resolve_source_dir(config)
    if source is None:
        return None
    return outbox_dir_at(source)


def outbox_dir_at(experiment: Path) -> Path:
    """The outbox directory of the experiment directory ``experiment``.

    Args:
        experiment: An experiment directory (a source, origin or working one).
    """
    return experiment / ".friendchip" / OUTBOX_DIRNAME


def item_label(path: Path) -> str:
    """``Pos03`` for ``Pos03_1-841.mp4``; the file stem when no position leads it.

    Args:
        path: A movie file.
    """
    m = _POS_RE.match(path.name)
    return m.group(1) if m else path.stem


@dataclass(frozen=True)
class OutboxRecord:
    """One queued album: what the stage asked to send. Immutable once written."""

    key: str
    kind: str
    stage: str
    title: str
    text_html: str
    items: list[dict[str, str]]
    created_at: str
    path: Path

    @property
    def state_path(self) -> Path:
        return self.path.with_name(f"{self.key}.state.json")

    @property
    def work_dir(self) -> Path:
        """Where the sender keeps stills and shrunk copies; removed when done."""
        return self.path.with_name(self.key)


@dataclass
class OutboxState:
    """The sender's progress on one record. Saved after every confirmed call."""

    chat_id: str = ""
    thread_id: int | None = None
    text_sent: bool = False
    #: One list of message ids per album part, in item order; empty until sent.
    parts: list[list[int]] = field(default_factory=list)
    #: One ``{"status", "detail"}`` per item, in record order.
    items: list[dict[str, str]] = field(default_factory=list)
    done: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "chat_id": self.chat_id,
            "thread_id": self.thread_id,
            "text_sent": self.text_sent,
            "parts": self.parts,
            "items": self.items,
            "done": self.done,
        }

    @classmethod
    def fresh(cls, n_items: int) -> OutboxState:
        return cls(items=[{"status": PENDING, "detail": ""} for _ in range(n_items)])

    def pending_indices(self) -> list[int]:
        return [i for i, it in enumerate(self.items) if it.get("status") == PENDING]


def _new_key(stage: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", stage).strip("-") or "stage"
    return f"{stamp}_{safe}"


def enqueue(
    config: Mapping[str, Any],
    *,
    stage: str,
    title: str,
    text_html: str,
    movies: Sequence[Path],
    kind: str = "raw",
) -> OutboxRecord | None:
    """Write one album record into the experiment's outbox; return it, or None.

    No network, no subprocess: this runs inside ``notify_stage_result`` at the
    end of a stage and must return in milliseconds. None when there is nothing to
    queue or no experiment directory to queue it in.

    **The same movies are never queued twice.** A record of the same kind over
    the same files that still has something pending wins: if it has posted
    nothing yet it is replaced by this one (a re-render before any send, a
    retried batch stage), and if its album is already part-way up it is returned
    as it is and nothing new is written (a re-run ``--position`` after a failed
    pass). A record whose album is done does not block a new one.

    Args:
        config: The experiment config; locates the outbox.
        stage: The stage that queued it: stored in the record and, sanitised, part
            of its key. The album caption does not show it.
        title: The album's first caption line, e.g. the experiment's name.
        text_html: The stage's message, already rendered as Telegram HTML; the
            sender posts it as its own message before the album.
        movies: The movie files, in album order. Missing files are dropped.
        kind: One of ``KINDS``.
    """
    from friendchip.config.store import save_json_atomic, utc_now_iso

    if kind not in KINDS:
        raise ValueError(f"unknown movie kind {kind!r}; expected one of {KINDS}")
    root = outbox_dir(config)
    existing = [Path(p) for p in movies if Path(p).is_file()]
    if root is None or not existing:
        return None
    wanted = sorted(str(p) for p in existing)
    for rec in records(config):
        if rec.kind != kind or sorted(it["path"] for it in rec.items) != wanted:
            continue
        state = load_state(rec)
        if not state.pending_indices():
            continue
        if state.text_sent or any(state.parts):
            return rec
        for stale in (rec.path, rec.state_path):
            with contextlib.suppress(OSError):
                stale.unlink()
    key = _new_key(stage)
    items = [{"label": item_label(p), "path": str(p)} for p in existing]
    path = root / f"{key}.json"
    created = utc_now_iso()
    save_json_atomic(path, {
        "schema": RECORD_SCHEMA,
        "key": key,
        "kind": kind,
        "stage": stage,
        "title": title,
        "text_html": text_html,
        "items": items,
        "created_at": created,
    }, sort_keys=False)
    return OutboxRecord(key, kind, stage, title, text_html, items, created, path)


def load_record(path: Path) -> OutboxRecord | None:
    """Read one record; None (logged) when it is unreadable or not a record.

    Args:
        path: A ``<key>.json`` file in an outbox.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("Unreadable outbox record %s: %s", path, exc)
        return None
    if not isinstance(raw, Mapping) or raw.get("schema") != RECORD_SCHEMA:
        return None
    items = [
        {"label": str(it.get("label") or ""), "path": str(it.get("path") or "")}
        for it in raw.get("items") or [] if isinstance(it, Mapping)
    ]
    return OutboxRecord(
        key=str(raw.get("key") or path.stem),
        kind=str(raw.get("kind") or "raw"),
        stage=str(raw.get("stage") or ""),
        title=str(raw.get("title") or ""),
        text_html=str(raw.get("text_html") or ""),
        items=items,
        created_at=str(raw.get("created_at") or ""),
        path=path,
    )


def load_state(record: OutboxRecord) -> OutboxState:
    """The record's state, or a fresh one (every item pending) when none is saved.

    A state whose item count does not match the record is read as fresh.

    Args:
        record: The queued album.
    """
    try:
        raw = json.loads(record.state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return OutboxState.fresh(len(record.items))
    if not isinstance(raw, Mapping):
        return OutboxState.fresh(len(record.items))
    items = [
        {"status": str(it.get("status") or PENDING), "detail": str(it.get("detail") or "")}
        for it in raw.get("items") or [] if isinstance(it, Mapping)
    ]
    if len(items) != len(record.items):
        return OutboxState.fresh(len(record.items))
    thread = raw.get("thread_id")
    return OutboxState(
        chat_id=str(raw.get("chat_id") or ""),
        thread_id=thread if isinstance(thread, int) else None,
        text_sent=bool(raw.get("text_sent")),
        parts=[[int(m) for m in part] for part in raw.get("parts") or []
               if isinstance(part, list)],
        items=items,
        done=bool(raw.get("done")),
    )


def save_state(record: OutboxRecord, state: OutboxState) -> None:
    """Write the sender's progress beside its record, atomically.

    Args:
        record: The queued album.
        state: Its progress, saved after every call Telegram confirms.
    """
    from friendchip.config.store import save_json_atomic

    save_json_atomic(record.state_path, state.to_json(), sort_keys=False)


def records(config: Mapping[str, Any]) -> list[OutboxRecord]:
    """Every record in the experiment's outbox, oldest first (the key is a timestamp).

    Args:
        config: The experiment config; locates the outbox.
    """
    root = outbox_dir(config)
    if root is None or not root.is_dir():
        return []
    out: list[OutboxRecord] = []
    for path in sorted(root.glob("*.json")):
        if path.name.endswith(".state.json") or path.name.startswith("."):
            continue
        rec = load_record(path)
        if rec is not None:
            out.append(rec)
    return out


def _relative_under(path: Path, root: Path) -> Path | None:
    """``path`` relative to ``root``, literally or once both are resolved; else None."""
    for p, r in ((path, root), (path.resolve(), root.resolve())):
        try:
            return p.relative_to(r)
        except ValueError:
            continue
    return None


#: The record key ``reroot_records`` adds: the experiment directory the record
#: was queued in before its paths were re-pointed.
REROOTED_FROM = "rerooted_from"


@dataclass
class RerootReport:
    """What ``reroot_records`` changed in one outbox, and what it left alone."""

    #: Item paths rewritten from the old root to the new one, over every record.
    rerooted: int = 0
    #: Pending items still naming a file under the old root, as stored.
    left: list[str] = field(default_factory=list)
    #: Records that could not be read or written; each one is left as it was.
    failed: list[str] = field(default_factory=list)


def reroot_records(
    outbox: Path, old_root: Path, new_root: Path, trees: Sequence[str]
) -> RerootReport:
    """Point an outbox's queued movies at the copies under ``new_root``.

    A record names each movie by its full path at queue time. When an experiment
    worked on in a local copy is returned to where it came from, the outbox
    moves with it, but its paths still name the local copy. An item is
    rewritten only when its file lies under ``old_root`` inside one of ``trees``
    (what was just copied) AND the same relative path is a file under
    ``new_root``; anything else keeps its path, and a pending one is reported in
    ``left``. A rewritten record also gains ``rerooted_from`` (``old_root``), so
    ``drop_superseded_records`` can still tell where it was queued;
    every other key stays as written and the schema is unchanged. A record
    nothing changes in is not rewritten, which makes a second call a no-op.
    Records whose album is done are skipped. Never raises for a record: one that
    cannot be read or written is named in ``failed`` and kept as it was.

    Args:
        outbox: The outbox directory to rewrite (``outbox_dir_at`` of ``new_root``).
        old_root: The experiment directory the records were queued in.
        new_root: The experiment directory now holding the outbox and the movies.
        trees: The ``old_root``-relative trees just copied to ``new_root``
            (``Movies``, ``Growth_rates_analysis``, ...); a file outside them is
            never re-rooted, even when ``new_root`` holds an older file there.
    """
    from friendchip.config.store import save_json_atomic

    report = RerootReport()
    if not outbox.is_dir():
        return report
    copied = [Path(t).parts for t in trees if Path(t).parts]
    for path in sorted(outbox.glob("*.json")):
        if path.name.endswith(".state.json") or path.name.startswith("."):
            continue
        rec = load_record(path)
        if rec is None:
            continue
        pending_idx = set(load_state(rec).pending_indices())
        if not pending_idx:
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            changed = 0
            for i, item in enumerate(raw.get("items") or []):
                if not isinstance(item, dict) or not item.get("path"):
                    continue
                rel = _relative_under(Path(str(item["path"])), old_root)
                if rel is None:
                    continue
                in_tree = any(rel.parts[: len(t)] == t for t in copied)
                target = new_root / rel
                if in_tree and target.is_file():
                    item["path"] = str(target)
                    changed += 1
                elif i in pending_idx:
                    report.left.append(str(item["path"]))
            if changed:
                raw[REROOTED_FROM] = str(old_root)
                save_json_atomic(path, raw, sort_keys=False)
                report.rerooted += changed
        except (OSError, ValueError, AttributeError) as exc:
            log.warning("Could not re-root outbox record %s: %s", path, exc)
            report.failed.append(path.name)
    return report


def _record_files(paths: Sequence[str], roots: Sequence[Path]) -> tuple[str, ...]:
    """Sorted item paths, each relative to the first of ``roots`` holding it."""
    out = []
    for raw in paths:
        p = Path(raw)
        rel = next(
            (r for r in (_relative_under(p, root) for root in roots) if r is not None),
            None,
        )
        out.append(rel.as_posix() if rel is not None else str(p))
    return tuple(sorted(out))


def record_signatures(outbox: Path, root: Path) -> dict[str, tuple[str, tuple[str, ...]]]:
    """Each record's key mapped to its kind and its ``root``-relative movie paths.

    What ``drop_superseded_records`` compares a record against: ``enqueue``
    replaces a record only by one of the same kind over the same files. Read-only;
    an unreadable record is left out.

    Args:
        outbox: An outbox directory (``outbox_dir_at`` of ``root``).
        root: The experiment directory the records were queued in.
    """
    out: dict[str, tuple[str, tuple[str, ...]]] = {}
    if not outbox.is_dir():
        return out
    for path in sorted(outbox.glob("*.json")):
        if path.name.endswith(".state.json") or path.name.startswith("."):
            continue
        rec = load_record(path)
        if rec is not None:
            out[rec.key] = (rec.kind, _record_files([it["path"] for it in rec.items], [root]))
    return out


def _has_send_progress(record: OutboxRecord) -> bool:
    """True when the sender has touched the record, or its state cannot be read.

    No state file is no progress. A state that does not parse, or one whose
    items do not match the record, counts as progress: it is kept, never guessed.
    """
    if not record.state_path.exists():
        return False
    try:
        raw = json.loads(record.state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    if not isinstance(raw, Mapping):
        return True
    items = raw.get("items") or []
    if not isinstance(items, list) or len(items) != len(record.items):
        return True
    return bool(
        raw.get("text_sent")
        or raw.get("done")
        or any(part for part in raw.get("parts") or [])
        or any(not isinstance(it, Mapping) or it.get("status", PENDING) != PENDING
               for it in items)
    )


def _remove_record(record: OutboxRecord) -> None:
    """Delete a record, its state and its work directory; raises ``OSError``."""
    import shutil

    for stale in (record.path, record.state_path):
        stale.unlink(missing_ok=True)
    shutil.rmtree(record.work_dir, ignore_errors=True)


@dataclass
class DropReport:
    """What ``drop_superseded_records`` removed from one outbox."""

    #: Record file names removed, each replaced in the outbox it was queued in.
    dropped: list[str] = field(default_factory=list)
    #: Records that matched but could not be removed; each one is left as it was.
    failed: list[str] = field(default_factory=list)


def drop_superseded_records(
    outbox: Path,
    queued_in: Path,
    new_root: Path,
    signatures: Mapping[str, tuple[str, tuple[str, ...]]],
) -> DropReport:
    """Remove copies of records the outbox they came from has since replaced.

    A copy of an outbox (an experiment worked on in a local copy, copied home
    more than once) never loses a file at the destination. When a record copied
    home is later replaced where it was queued (``enqueue`` replaces an unsent
    record over the same movies), the copy stays beside its replacement and both
    would be sent. A record here is removed, with its state and work
    directory, only when ALL of these hold:

    * its key is not in ``signatures`` (the outbox it came from no longer has it);
    * it was queued in ``queued_in``: an item names a file under it, or
      ``reroot_records`` stamped it as re-pointed from there, so a record queued
      at ``new_root`` itself is never touched;
    * the sender has not touched it (no state, or a state with nothing sent);
    * a record in ``signatures`` has the same kind and the same movies, relative
      to their experiment directory: its replacement. A record only absent,
      with no replacement, is kept.

    Never raises for a record: one that cannot be removed is named in ``failed``.

    Args:
        outbox: The outbox to prune (``outbox_dir_at`` of ``new_root``).
        queued_in: The experiment directory the copied records were queued in.
        new_root: The experiment directory holding ``outbox``.
        signatures: ``record_signatures`` of ``queued_in``'s outbox, read before
            the copy (a move empties it).
    """
    report = DropReport()
    if not outbox.is_dir():
        return report
    replacements = set(signatures.values())
    for path in sorted(outbox.glob("*.json")):
        if path.name.endswith(".state.json") or path.name.startswith("."):
            continue
        rec = load_record(path)
        if rec is None or rec.key in signatures:
            continue
        paths = [it["path"] for it in rec.items]
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            stamped = raw.get(REROOTED_FROM) if isinstance(raw, Mapping) else None
            from_queued = any(_relative_under(Path(p), queued_in) is not None
                              for p in paths if p) or (
                bool(stamped) and _relative_under(Path(str(stamped)), queued_in)
                == Path(".")
            )
            if not from_queued or _has_send_progress(rec):
                continue
            sig = (rec.kind, _record_files(paths, [queued_in, new_root]))
            if sig not in replacements:
                continue
            _remove_record(rec)
        except (OSError, ValueError) as exc:
            log.warning("Could not drop superseded outbox record %s: %s", path, exc)
            report.failed.append(path.name)
            continue
        report.dropped.append(path.name)
    return report


def duplicate_pending_records(
    outbox: Path, roots: Sequence[Path]
) -> list[list[OutboxRecord]]:
    """Groups of pending records that would post the same album, oldest first.

    ``enqueue`` never queues the same movies twice in one outbox, but a copy of
    an outbox can: a record queued at an experiment's origin and one queued in
    its local working copy over the same movies are both pending there after the
    copy is carried home. Two records match when they have the same
    kind and the same movies, each path taken relative to the first of ``roots``
    holding it, so a movie still named by its working-directory path matches
    the same file at the origin. A record with nothing pending is never in a
    group. Read-only: ``dedupe_pending_records`` is what keeps one. Never raises
    for a record; an unreadable one is left out.

    Args:
        outbox: The outbox to look in (``outbox_dir_at`` of the first root).
        roots: The experiment directories the records may name movies under,
            e.g. the origin and the working directory.
    """
    groups: dict[tuple[str, tuple[str, ...]], list[OutboxRecord]] = {}
    if not outbox.is_dir():
        return []
    for path in sorted(outbox.glob("*.json")):
        if path.name.endswith(".state.json") or path.name.startswith("."):
            continue
        rec = load_record(path)
        if rec is None or not load_state(rec).pending_indices():
            continue
        sig = (rec.kind, _record_files([it["path"] for it in rec.items], roots))
        groups.setdefault(sig, []).append(rec)
    return [group for group in groups.values() if len(group) > 1]


def holds_records(outbox: Path) -> bool:
    """True when the outbox directory holds at least one record file, readable or not.

    Args:
        outbox: An outbox directory; an absent one holds nothing.
    """
    if not outbox.is_dir():
        return False
    return any(
        not (path.name.endswith(".state.json") or path.name.startswith("."))
        for path in outbox.glob("*.json")
    )


@dataclass
class DedupeReport:
    """What ``dedupe_pending_records`` kept and removed in one outbox."""

    #: One ``(kept record file name, removed record file names)`` per group.
    kept: list[tuple[str, list[str]]] = field(default_factory=list)
    #: Groups that still hold more than one pending record: several were
    #: part-way sent, one could not be removed, or nothing was tried.
    held: list[list[OutboxRecord]] = field(default_factory=list)
    #: Records that could not be removed; each one is left as it was.
    failed: list[str] = field(default_factory=list)
    #: True when the outbox's sender lock could not be taken, so nothing was tried.
    sender_busy: bool = False


def dedupe_pending_records(outbox: Path, roots: Sequence[Path]) -> DedupeReport:
    """Keep one pending record per album where a copied outbox holds several.

    The groups are ``duplicate_pending_records``'s: same kind, same movies. In
    each group the record with send progress is kept (its album is part-way up,
    and only its state can finish it without posting again); when none has any,
    the newest is kept, by key, which is a timestamp. Every other record without
    send progress is removed, with its state and work directory. A record with
    send progress is never removed, so a group in which several have some keeps
    all of those and is returned in ``held`` (user decision 2026-11-22).

    Removal happens under the outbox's sender lock: a sender that is live there
    may be about to post a record this would remove, so when the lock cannot be
    taken nothing is removed and every group is returned in ``held``.

    The caller must know that no outbox still holds the removed records to carry
    them back: a copy never deletes at its destination, so a record removed here
    and copied in again would be posted once the kept one is done. Never raises
    for a record: one that cannot be removed is named in ``failed``.

    Args:
        outbox: The outbox to prune (``outbox_dir_at`` of the first root).
        roots: The experiment directories the records may name movies under,
            e.g. the origin and the working directory.
    """
    report = DedupeReport()
    if not duplicate_pending_records(outbox, roots):
        return report
    with _sender_lock_at(outbox) as lock:
        # Read again under the lock: a sender may have finished one meanwhile.
        groups = duplicate_pending_records(outbox, roots)
        if lock is None:
            report.sender_busy = True
            report.held = groups
            return report
        for group in groups:
            touched = [rec for rec in group if _has_send_progress(rec)]
            keep = touched or [group[-1]]  # oldest first, so the last is the newest
            removed: list[str] = []
            left = list(keep)
            for rec in group:
                if any(rec is kept for kept in keep):
                    continue
                try:
                    _remove_record(rec)
                except OSError as exc:
                    log.warning("Could not drop duplicate outbox record %s: %s",
                                rec.path, exc)
                    report.failed.append(rec.path.name)
                    left.append(rec)
                    continue
                removed.append(rec.path.name)
            if removed:
                report.kept.append((keep[-1].path.name, removed))
            if len(left) > 1:
                report.held.append(sorted(left, key=lambda rec: rec.path.name))
    return report


@dataclass(frozen=True)
class PendingAlbum:
    """A record with items still to send, for ``--list``, ``status`` and ``batch``."""

    record: OutboxRecord
    pending_labels: list[str]


def pending(config: Mapping[str, Any]) -> list[PendingAlbum]:
    """The records that still hold a pending item, oldest first. Never raises.

    Args:
        config: The experiment config; locates the outbox.
    """
    out: list[PendingAlbum] = []
    try:
        for rec in records(config):
            state = load_state(rec)
            idx = state.pending_indices()
            if idx:
                out.append(PendingAlbum(rec, [rec.items[i]["label"] for i in idx]))
    except Exception:
        log.debug("Could not read the notification outbox.", exc_info=True)
    return out


def pending_count(config: Mapping[str, Any]) -> int:
    """How many movies are queued and not yet sent, over every record.

    Args:
        config: The experiment config; locates the outbox.
    """
    return sum(len(p.pending_labels) for p in pending(config))


#: A sender touches its lock after every item, so a lock this old was left by a
#: killed sender. Long, because one 48 MB upload on a slow link takes minutes,
#: and two senders on one album post it twice.
SENDER_LOCK_STALE_S = 900.0


@contextlib.contextmanager
def sender_lock(config: Mapping[str, Any]) -> Generator[Path | None]:
    """Hold the experiment's sender lock, or yield None when another sender has it.

    One sender per experiment: ``batch``'s post-experiment send and a ``--watch``
    tab would otherwise both post the same album. ``O_CREAT | O_EXCL`` for the
    reason ``_experiment_creation_lock`` gives (the experiment is often on CIFS).
    The holder calls ``touch_lock`` per item; a lock untouched for
    ``SENDER_LOCK_STALE_S`` is taken over.

    Args:
        config: The experiment config; the lock lives in its outbox.
    """
    root = outbox_dir(config)
    if root is None:
        yield None
        return
    with _sender_lock_at(root) as lock:
        yield lock


@contextlib.contextmanager
def _sender_lock_at(root: Path) -> Generator[Path | None]:
    """``sender_lock`` for the outbox directory ``root`` itself."""
    lock = root / ".sender.lock"
    held = False
    try:
        root.mkdir(parents=True, exist_ok=True)
        for _attempt in range(2):
            try:
                fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                held = True
                break
            except FileExistsError:
                try:
                    age = time.time() - lock.stat().st_mtime
                except OSError:
                    continue
                if age <= SENDER_LOCK_STALE_S:
                    break
                log.info("Taking over a stale sender lock (%.0f s old): %s", age, lock)
                with contextlib.suppress(OSError):
                    lock.unlink()
    except OSError:
        log.debug("Sender lock unavailable.", exc_info=True)
    try:
        yield lock if held else None
    finally:
        if held:
            with contextlib.suppress(OSError):
                lock.unlink()


def touch_lock(lock: Path | None) -> None:
    """Mark a held sender lock as alive, so no other sender takes it over.

    Args:
        lock: What ``sender_lock`` yielded; None does nothing.
    """
    if lock is not None:
        with contextlib.suppress(OSError):
            os.utime(lock)


def find_movies(config: Mapping[str, Any], position: str, kind: str) -> list[Path]:
    """One position's movies of one kind, for ``notify send --position``.

    ``raw``: ``Movies/PosNN_*.mp4`` (the movies side tool). ``growth``:
    ``Growth_rates_analysis/whole_chamber/movies/[<split>/]PosNN_*.mp4``.
    ``interface``: ``Growth_rates_analysis/interface*_<R>um/movies/[<split>/]PosNN_*.mp4``.
    A killed render's ``*.tmp.mp4`` is never offered.

    Args:
        config: The experiment config; locates the experiment directory.
        position: ``PosNN`` (case-insensitive).
        kind: One of ``KINDS``.
    """
    from friendchip.io.scopes import WHOLE_CHAMBER, is_interface_scope, scope_output_dir

    if kind not in KINDS:
        raise ValueError(f"unknown movie kind {kind!r}; expected one of {KINDS}")
    source = _resolve_source_dir(config)
    if source is None:
        return []
    pos = position.strip()
    analysis = source / "Growth_rates_analysis"
    if kind == "raw":
        # Top level only: `Movies/single_track/` holds another tool's movies.
        roots = [source / "Movies"]
    elif kind == "growth":
        roots = [scope_output_dir(analysis, WHOLE_CHAMBER) / "movies"]
    else:
        roots = sorted(
            d / "movies" for d in analysis.iterdir()
            if d.is_dir() and is_interface_scope(d.name)
        ) if analysis.is_dir() else []
    found: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        candidates = list(root.glob("*.mp4"))
        if kind != "raw":
            candidates += list(root.glob("*/*.mp4"))  # one directory per split
        for path in sorted(candidates):
            if path.name.endswith(".tmp.mp4"):
                continue
            if item_label(path).lower() == pos.lower():
                found.append(path)
    return found
