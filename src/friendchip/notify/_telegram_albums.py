"""The Telegram movie sender: the outbox's albums, uploaded one movie at a time.

Run by ``friendchip notify send`` (by hand, ``--watch``, or ``batch`` after each
experiment), never by a stage: a stage only writes the outbox record
(``outbox.enqueue``).

For each queued record, oldest first:

1. The stage's text goes out as its own message, so the album captions stay a
   short progress line and the 1024-character caption limit never bites.
2. Each album part (at most 10 movies; 20 positions = 2 parts) is posted at once
   with a still frame of each movie as a placeholder captioned ``uploading…``,
   and its message ids are saved against the record.
3. One movie at a time, ``editMessageMedia`` swaps a placeholder for its movie,
   and the part's first caption is edited to the new count (``3 of 10
   pending`` → ``all 10 sent``). A swap Telegram refuses outright (a 4xx) is
   sent instead as a reply to the album. A movie over ``UPLOAD_LIMIT_BYTES``
   goes full size over MTProto when the user has set that up
   (``_telegram_mtproto``); otherwise, or if that fails, it is
   shrunk first (``shrink_mp4``), and one that still does not fit is named by
   its path in the caption.

**Resumable, and nothing goes twice.** The state is saved after every call
Telegram confirms, so a killed sender picks up at the first unconfirmed item; a
repeated ``editMessageMedia`` replaces a placeholder with the same movie, which
posts nothing new. One window cannot be closed: a sender killed after Telegram
accepted an album part but before its ids were saved posts that part again.

A rate limit (429) is waited out (``retry_after``) and retried; a server error
or a network failure leaves the item pending for the next run, as does a topic
that cannot be resolved right now (``_TopicRouting.SKIP``).
"""

from __future__ import annotations

import contextlib
import json
import logging
import shutil
import time
import urllib.error
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import _telegram, _telegram_mtproto
from . import outbox as ob
from ._common import (
    _post_json,
    _post_multipart_json,
    _TopicRouting,
    captured_error_body,
    describe_http_error,
)

log = logging.getLogger(__name__)

#: The Bot API takes uploads of up to 50 MB; 48 leaves room for the multipart
#: framing. A movie over it is shrunk first.
UPLOAD_LIMIT_BYTES = 48 * 1024 * 1024
#: Telegram's album size (sendMediaGroup takes 2-10 items).
ALBUM_SIZE = 10
#: How many times one call waits out a 429 before the item is left for later.
_MAX_RATE_LIMIT_RETRIES = 5
#: The longest single wait honoured, so a pathological retry_after cannot park
#: the sender for an hour; past it the item stays pending for the next run.
_MAX_RETRY_AFTER_S = 300.0


class TransientFailure(RuntimeError):
    """Stop this record and keep it pending: a network or server failure, a rate
    limit past its bound, or a 401/403/404 (credentials, membership, the chat)."""


class Refused(RuntimeError):
    """A definitive refusal (a 4xx other than 429, or ``ok: false``)."""


def _is_not_modified(exc: BaseException) -> bool:
    """Telegram's 400 for an edit that changes nothing: the edit already landed."""
    body = captured_error_body(exc).decode("utf-8", "replace").lower()
    return "message is not modified" in body


def _retry_after(exc: urllib.error.HTTPError) -> float:
    hint = _telegram._retry_after_hint(exc)
    try:
        return float(hint)
    except ValueError:
        return 5.0


@dataclass
class _Api:
    """One Telegram Bot API caller: waits out 429s, classifies everything else."""

    token: str
    sleep: Callable[[float], None] = time.sleep

    def call(
        self,
        method: str,
        payload: Mapping[str, Any] | None = None,
        *,
        files: Mapping[str, Path] | None = None,
    ) -> Any:
        url = _telegram._telegram_url(self.token, method)
        for _attempt in range(_MAX_RATE_LIMIT_RETRIES + 1):
            try:
                if files:
                    fields = {
                        k: v if isinstance(v, str) else json.dumps(v)
                        for k, v in (payload or {}).items()
                    }
                    answer = _post_multipart_json(url, fields, files)
                else:
                    answer = _post_json(url, dict(payload or {}), timeout=30)
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    wait = _retry_after(exc)
                    if wait > _MAX_RETRY_AFTER_S:
                        raise TransientFailure(
                            f"{method}: rate limited for {wait:.0f} s"
                        ) from exc
                    log.info("%s: rate limited; waiting %.0f s", method, wait)
                    self.sleep(wait)
                    continue
                if exc.code in (401, 403, 404):
                    # The token, the bot's membership or the chat: nothing a reply
                    # would fix, and marking every item refused would end the album
                    # for good. Stop the record; the next pass retries it.
                    raise TransientFailure(f"{method}: {describe_http_error(exc)}") from exc
                if 400 <= exc.code < 500:
                    if _is_not_modified(exc):
                        return {}
                    raise Refused(f"{method}: {describe_http_error(exc)}") from exc
                raise TransientFailure(f"{method}: {describe_http_error(exc)}") from exc
            except (urllib.error.URLError, OSError) as exc:
                raise TransientFailure(f"{method}: {describe_http_error(exc)}") from exc
            if answer.get("ok") is False:
                raise Refused(f"{method}: {answer.get('description')!r}")
            return answer.get("result")
        raise TransientFailure(f"{method}: still rate limited after {_MAX_RATE_LIMIT_RETRIES} waits")


# The two media helpers live in `runners._helpers.video` (the one MP4 door) and
# pull numpy and cv2 in, which `friendchip.notify` must not do at import.
# Module attributes, so a test can replace them.
def make_still(movie: Path, out_jpg: Path) -> bool:
    from friendchip.runners._helpers import still_frame

    return still_frame(movie, out_jpg)


def make_plain_still(out_jpg: Path) -> bool:
    """A grey placeholder, for a movie no frame could be read from (or that is gone)."""
    import cv2
    import numpy as np

    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", np.full((240, 320, 3), 96, dtype=np.uint8))
    if not ok:
        return False
    out_jpg.write_bytes(buf.tobytes())
    return True


def shrink(movie: Path, out_mp4: Path) -> bool:
    from friendchip.runners._helpers import shrink_mp4

    return shrink_mp4(movie, out_mp4, max_bytes=UPLOAD_LIMIT_BYTES)


def make_thumb(movie: Path, out_jpg: Path) -> bool:
    """The video's thumbnail for an MTProto upload: Telegram wants at most 320 px."""
    from friendchip.runners._helpers import still_frame

    return still_frame(movie, out_jpg, max_side=320)


@dataclass
class SendReport:
    """What one pass of the sender did, for the CLI's output and exit code."""

    sent: int = 0
    #: Of ``sent``: movies over the Bot API's limit placed full size over MTProto.
    full_quality: int = 0
    replies: int = 0
    path_only: int = 0
    missing: int = 0
    refused: int = 0
    albums_done: int = 0
    still_pending: int = 0
    stopped: list[str] = field(default_factory=list)
    skipped: str = ""


def _parts(n: int) -> list[list[int]]:
    return [list(range(i, min(i + ALBUM_SIZE, n))) for i in range(0, n, ALBUM_SIZE)]


def _item_caption(record: ob.OutboxRecord, state: ob.OutboxState, i: int) -> str:
    label = _telegram._html(record.items[i]["label"])
    status = state.items[i]["status"]
    detail = _telegram._html(state.items[i].get("detail") or "")
    if status == ob.PENDING:
        return f"{label} · uploading…"
    if status == ob.REPLY:
        return f"{label} · sent as a reply below"
    if status == ob.PATH_ONLY:
        return f"{label} · too large to send; on disk: <code>{detail}</code>"
    if status == ob.MISSING:
        return f"{label} · the file is gone: <code>{detail}</code>"
    if status == ob.REFUSED:
        return f"{label} · Telegram refused it ({detail})"
    return label


def _head_caption(
    record: ob.OutboxRecord, state: ob.OutboxState, part_index: int
) -> str:
    """The first caption of a part: the album line, its count, and its own item."""
    parts = _parts(len(record.items))
    members = parts[part_index]
    left = sum(1 for i in members if state.items[i]["status"] == ob.PENDING)
    title = _telegram._html(record.title or "FriendChip")
    where = f" · part {part_index + 1}/{len(parts)}" if len(parts) > 1 else ""
    count = (
        f"{left} of {len(members)} pending" if left
        else f"all {len(members)} done"
    )
    head = f"🎬 <b>{title}</b> — {_telegram._html(record.kind)} movies{where} · {count}"
    return head + "\n" + _item_caption(record, state, members[0])


def _caption_for(record: ob.OutboxRecord, state: ob.OutboxState, i: int) -> str:
    for p, members in enumerate(_parts(len(record.items))):
        if members[0] == i:
            return _head_caption(record, state, p)
    return _item_caption(record, state, i)


class _RecordSender:
    def __init__(
        self,
        record: ob.OutboxRecord,
        state: ob.OutboxState,
        api: _Api,
        chat_id: str,
        thread_id: int | None,
        on_item: Callable[[], None],
        report: SendReport,
        say: Callable[[str], None],
        mtproto: _telegram_mtproto.MtprotoUploader | None = None,
    ) -> None:
        self.mtproto = mtproto
        self.record = record
        self.state = state
        self.api = api
        self.chat_id = chat_id
        self.thread_id = thread_id
        self.on_item = on_item
        self.report = report
        self.say = say

    def _where(self) -> dict[str, Any]:
        out: dict[str, Any] = {"chat_id": self.chat_id}
        if self.thread_id:
            out["message_thread_id"] = self.thread_id
        return out

    def _save(self) -> None:
        ob.save_state(self.record, self.state)

    def run(self) -> None:
        if not self.state.text_sent:
            if self.record.text_html:
                for chunk in _telegram._chunk_html(self.record.text_html, _telegram._MAX_TEXT):
                    self.api.call("sendMessage", {
                        **self._where(), "text": chunk, "parse_mode": "HTML",
                    })
            self.state.text_sent = True
            self._save()
        parts = _parts(len(self.record.items))
        while len(self.state.parts) < len(parts):
            self.state.parts.append([])
        for p, members in enumerate(parts):
            if not self.state.parts[p]:
                self._post_placeholders(p, members)
            for i in members:
                if self.state.items[i]["status"] == ob.PENDING:
                    self._fill(p, i)
                    self.on_item()

    def _still(self, i: int) -> Path:
        """The item's placeholder photo; a plain grey one when no frame can be read.

        A movie that is gone is settled as missing HERE, before the album is
        posted: raising instead stopped the record on every pass and its album
        never went out.
        """
        movie = Path(self.record.items[i]["path"])
        out = self.record.work_dir / "stills" / f"{i:03d}_{movie.stem}.jpg"
        if not movie.is_file():
            if self.state.items[i]["status"] == ob.PENDING:
                self.state.items[i] = {"status": ob.MISSING, "detail": str(movie)}
                self.report.missing += 1
        elif out.is_file() or make_still(movie, out):
            return out
        plain = self.record.work_dir / "stills" / f"{i:03d}_plain.jpg"
        if plain.is_file() or make_plain_still(plain):
            return plain
        raise Refused(f"no placeholder image could be made for {movie}")

    def _post_placeholders(self, p: int, members: list[int]) -> None:
        stills = {f"still{k}": self._still(i) for k, i in enumerate(members)}
        captions = [_caption_for(self.record, self.state, i) for i in members]
        if len(members) == 1:
            msg = self.api.call(
                "sendPhoto",
                {**self._where(), "caption": captions[0], "parse_mode": "HTML"},
                files={"photo": stills["still0"]},
            )
            ids = [int(msg["message_id"])] if isinstance(msg, Mapping) else []
        else:
            media = [
                {"type": "photo", "media": f"attach://still{k}",
                 "caption": captions[k], "parse_mode": "HTML"}
                for k in range(len(members))
            ]
            msgs = self.api.call(
                "sendMediaGroup", {**self._where(), "media": media}, files=stills
            )
            ids = [int(m["message_id"]) for m in msgs or [] if isinstance(m, Mapping)]
        if len(ids) != len(members):
            raise TransientFailure(
                f"sendMediaGroup answered {len(ids)} message(s) for {len(members)}"
            )
        self.state.parts[p] = ids
        self._save()
        self.say(f"  album part {p + 1}: {len(members)} placeholder(s) posted")

    def _fill(self, p: int, i: int) -> None:
        item = self.record.items[i]
        movie = Path(item["path"])
        members = _parts(len(self.record.items))[p]
        message_id = self.state.parts[p][members.index(i)]
        head_id = self.state.parts[p][0]
        if not movie.is_file():
            self._finish(p, i, ob.MISSING, str(movie))
            return
        # The caption the movie will carry once it is in place.
        self.state.items[i] = {"status": ob.SENT, "detail": ""}
        caption = _caption_for(self.record, self.state, i)
        self.state.items[i] = {"status": ob.PENDING, "detail": ""}
        size = movie.stat().st_size
        if (
            size > UPLOAD_LIMIT_BYTES
            and size <= _telegram_mtproto.MTPROTO_LIMIT_BYTES
            and self.mtproto is not None
            and self._place_full_size(message_id, i, movie, caption)
        ):
            self.report.full_quality += 1
            self._finish(p, i, ob.SENT, "", edit_own_caption=False)
            return
        upload = movie
        if size > UPLOAD_LIMIT_BYTES:
            shrunk = self.record.work_dir / "shrunk" / movie.name
            if not (shrunk.is_file() or shrink(movie, shrunk)):
                self._finish(p, i, ob.PATH_ONLY, str(movie))
                return
            upload = shrunk
        media = {
            "type": "video", "media": "attach://movie", "caption": caption,
            "parse_mode": "HTML", "supports_streaming": True,
        }
        try:
            self.api.call(
                "editMessageMedia",
                {"chat_id": self.chat_id, "message_id": message_id, "media": media},
                files={"movie": upload},
            )
        except Refused as exc:
            log.info("editMessageMedia refused for %s (%s); sending as a reply", item["label"], exc)
            try:
                self.api.call(
                    "sendVideo",
                    {
                        **self._where(),
                        "caption": _telegram._html(f"{self.record.title} · {item['label']}"),
                        "parse_mode": "HTML",
                        "supports_streaming": True,
                        "reply_parameters": {
                            "message_id": head_id, "allow_sending_without_reply": True,
                        },
                    },
                    files={"video": upload},
                )
            except Refused as exc2:
                self._finish(p, i, ob.REFUSED, str(exc2)[:200])
                return
            self._finish(p, i, ob.REPLY, "", edit_own_caption=True)
            return
        self._finish(p, i, ob.SENT, "", edit_own_caption=False)

    def _place_full_size(self, message_id: int, i: int, movie: Path, caption: str) -> bool:
        """The movie, full size, over MTProto; False = the Bot API route."""
        assert self.mtproto is not None
        thumb: Path | None = self.record.work_dir / "thumbs" / f"{i:03d}.jpg"
        if not (thumb.is_file() or make_thumb(movie, thumb)):
            thumb = None
        return self.mtproto.place_movie(message_id, movie, caption, thumb)

    def _finish(
        self, p: int, i: int, status: str, detail: str, *, edit_own_caption: bool = True
    ) -> None:
        self.state.items[i] = {"status": status, "detail": detail}
        self._save()
        counter = {
            ob.SENT: "sent", ob.REPLY: "replies", ob.PATH_ONLY: "path_only",
            ob.MISSING: "missing", ob.REFUSED: "refused",
        }[status]
        setattr(self.report, counter, getattr(self.report, counter) + 1)
        self.say(f"  {self.record.items[i]['label']}: {status}{(' — ' + detail) if detail else ''}")
        members = _parts(len(self.record.items))[p]
        targets: list[int] = []
        if edit_own_caption and members[0] != i:
            targets.append(i)
        if edit_own_caption or members[0] != i:
            # The swapped-in head already carries the new count in its caption.
            targets.append(members[0])
        for t in dict.fromkeys(targets):
            message_id = self.state.parts[p][members.index(t)]
            # Best effort: a caption that lags its movie is cosmetic, and must not
            # turn a delivered movie into a pending one.
            with contextlib.suppress(Refused, TransientFailure):
                self.api.call("editMessageCaption", {
                    "chat_id": self.chat_id, "message_id": message_id,
                    "caption": _caption_for(self.record, self.state, t),
                    "parse_mode": "HTML",
                })


def send_pending(
    config: Mapping[str, Any],
    *,
    say: Callable[[str], None] = lambda _s: None,
    sleep: Callable[[float], None] = time.sleep,
    on_item: Callable[[], None] = lambda: None,
) -> SendReport:
    """Send every pending item of the experiment's outbox through Telegram.

    The caller holds ``outbox.sender_lock``. Never raises for a send failure: a
    transient one stops the record it hit (named in ``report.stopped``) and the
    next record is tried; the items stay pending for the next run.

    Args:
        config: The experiment config: credentials (from the environment, as for
            every notification), the chat, the per-experiment topic, the outbox.
        say: Called with one line per thing done, for the CLI.
        sleep: Waits out a rate limit (a test passes a recorder).
        on_item: Called after each item settles (the CLI touches the lock).
    """
    from ._common import _notif_section

    report = SendReport()
    notif = _notif_section(config)
    token, chat_id = _telegram.credentials(notif)
    if not token or not chat_id:
        report.skipped = _telegram.missing_credentials_reason(notif) or "not configured"
        report.still_pending = ob.pending_count(config)
        return report
    api = _Api(token, sleep=sleep)
    todo = [rec for rec in ob.records(config) if ob.load_state(rec).pending_indices()]
    if not todo:
        return report
    # The stage no longer touches the network for movies, so this may be the
    # experiment's FIRST topic create: take the lock a stage's pre-create takes,
    # or the two race and one topic is orphaned.
    from friendchip.notify import _experiment_creation_lock

    with _experiment_creation_lock(config):
        thread_id, routing = _telegram.resolve_topic_routing(config, notif, token, chat_id)
    if routing is _TopicRouting.SKIP:
        report.stopped.append("the experiment's topic could not be resolved now")
        report.still_pending = ob.pending_count(config)
        return report
    # Full-size movies past the Bot API's limit, when the user has set it up;
    # None keeps the shrunk copy. Connects on the first large movie.
    mtproto = _telegram_mtproto.uploader_for(
        config, token, str(chat_id), keepalive=on_item, say=say
    )
    try:
        _send_records(todo, api, str(chat_id), thread_id, on_item, report, say, mtproto)
    finally:
        if mtproto is not None:
            mtproto.close()
    report.still_pending = ob.pending_count(config)
    return report


def _send_records(
    todo: list[ob.OutboxRecord],
    api: _Api,
    chat_id: str,
    thread_id: int | None,
    on_item: Callable[[], None],
    report: SendReport,
    say: Callable[[str], None],
    mtproto: _telegram_mtproto.MtprotoUploader | None,
) -> None:
    for rec in todo:
        state = ob.load_state(rec)
        if state.chat_id and state.chat_id != str(chat_id):
            # Sent to another chat before: those message ids mean nothing here.
            say(f"{rec.key}: the chat changed since the last send; starting this album again")
            state = ob.OutboxState.fresh(len(rec.items))
        if not state.chat_id:
            state.chat_id = str(chat_id)
            state.thread_id = thread_id
        say(f"{rec.key}: {len(state.pending_indices())} of {len(rec.items)} movie(s) to send")
        sender = _RecordSender(rec, state, api, str(chat_id), state.thread_id,
                               on_item, report, say, mtproto)
        try:
            sender.run()
        except TransientFailure as exc:
            report.stopped.append(f"{rec.key}: {exc}")
            say(f"{rec.key}: stopped, will retry — {exc}")
            continue
        except Refused as exc:
            # Refused before any movie could be placed (the text or the album
            # itself): nothing to fall back to, and retrying sends the same request.
            report.stopped.append(f"{rec.key}: {exc}")
            say(f"{rec.key}: refused — {exc}")
            continue
        except Exception as exc:
            # A share hiccup in a state write, an answer that cannot be read: this
            # record stays pending, and neither a --watch tab nor the next record
            # dies with it.
            log.warning("Sending %s failed; left pending.", rec.key, exc_info=True)
            report.stopped.append(f"{rec.key}: {type(exc).__name__}: {exc}")
            say(f"{rec.key}: stopped, will retry — {type(exc).__name__}: {exc}")
            continue
        if not state.pending_indices():
            state.done = True
            ob.save_state(rec, state)
            shutil.rmtree(rec.work_dir, ignore_errors=True)
            report.albums_done += 1
