"""The Discord notification backend — webhook-only, with per-experiment threads.

Why webhook-only. The whole reason this backend exists is setup friction: a
Discord webhook is *right-click channel → Integrations → New Webhook → copy URL*,
against Telegram's BotFather → add bot to group → hunt for the chat id. The
moment a bot application and a token come back, that argument evaporates — so
this backend never asks for one, and the per-experiment threads below are built
out of the webhook-execute payload alone.

**The setup instruction is not "make a webhook", it is "make a webhook on a FORUM
channel".** ``thread_name`` requires the webhook's channel to be a forum or media
channel; on an ordinary text channel there is no webhook thread creation at all.
A webhook pointed at a text channel therefore degrades to ``GENERAL`` (post to
the channel root) rather than failing — wrong channel type is a *definitive*
answer, exactly like Telegram's "this chat is not a forum".

**The parent-id trap.** ``?wait=true`` returns the created message, whose
``channel_id`` is documented only as "the channel the message was sent in". Every
source says that is the NEW thread for a ``thread_name`` execute, and it is the
only reading that makes ``?wait=true`` useful here — but if it were ever the
parent forum channel instead, caching it would post every experiment into the
forum root and *look like it worked*. So this backend does not trust it: it reads
the webhook object once (a plain GET on the webhook URL returns its
``channel_id``) and refuses to cache an id equal to the parent. See
``_thread_id_from_execute``.

**Every request must carry a User-Agent.** Discord is behind Cloudflare, which
403s a default-library UA before the API sees the request. See ``_USER_AGENT``.

Differences from Telegram that change the code, not just the constants:

* content caps at **2000** chars (Telegram: 4096), so a long stage message is
  split across messages rather than truncated by the API;
* one multipart POST carries up to **10** attachments — no sendPhoto /
  sendMediaGroup split;
* the webhook rate limit (roughly 5 requests / 2 s) is answered with **HTTP 429 +
  retry_after**, which must be honoured or plot batches silently drop. Telegram's
  limits never bit, so ``notify.py`` had no backoff before this.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from friendchip import __version__

from ._common import (
    IntroMessage,
    LiveProbe,
    ProbeCheck,
    StageMessage,
    _env_name,
    _experiment_topic_name,
    _get_json,
    _multipart_body,
    _resolve_source_dir,
    _TopicRouting,
    _urlopen,
    _with_default_headers,
    captured_error_body,
    chunk_on_lines,
    describe_http_error,
)
from ._switches import notify_switch

DEFAULT_WEBHOOK_ENV = "FRIENDCHIP_DISCORD_WEBHOOK"

#: **Required.** Cloudflare 403s (error code 1010) any request without a real
#: User-Agent before it reaches Discord's API; a mocked test cannot see this, so
#: `UserAgentTests` asserts the HEADER. Overrides `_common.USER_AGENT` because
#: Discord requires this exact FORM, `DiscordBot (<url>, <version>)`.
_USER_AGENT = f"DiscordBot (https://github.com/cxen/FriendChip, {__version__})"

#: Discord's per-message content limit. Exceeding it is a 400, not a truncation.
_MAX_CONTENT = 2000
#: Attachments per message.
_MAX_ATTACHMENTS = 10
#: Thread (forum post) name limit.
_MAX_THREAD_NAME = 100
#: 429 retries before giving up and reporting the send as transiently failed.
_MAX_RETRIES = 3
#: Ceiling on a server-supplied ``retry_after``, so a pathological value cannot
#: park a stage's notification for minutes.
_MAX_RETRY_SLEEP_S = 10.0
_TIMEOUT = 10
_UPLOAD_TIMEOUT = 30
#: Thread creation is the one fragile call — same reasoning as Telegram's.
_THREAD_CREATE_TIMEOUT = 15

log = logging.getLogger(__name__)

NAME = "discord"


class _DefinitiveError(Exception):
    """A 4xx that is an answer, not a blip: retrying cannot change it."""


class _TransientError(Exception):
    """A 5xx / rate limit / network failure: the next stage may well succeed."""


class _RejectedError(Exception):
    """The request was refused for a reason that says nothing about the channel.

    401/403 (bad credential, or Cloudflare refusing the client outright) and 404
    (the webhook is gone). These are 4xx, but reading them as "this channel
    cannot host threads" is a category error — and an expensive one, because that
    verdict gets CACHED and permanently downgrades the experiment to the channel
    root. Measured 2026-08-24: a missing User-Agent produced a Cloudflare 403,
    which the original blanket 4xx rule filed as a definitive channel refusal and
    wrote to the sidecar. Routed to SKIP, and never cached.
    """


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


def _resolve_webhook_url(notif: Mapping[str, Any]) -> str:
    """Return the webhook URL from config, else from the named env var.

    Note the asymmetry with Telegram: a chat id is not a secret and may sit in a
    committed config, but a **webhook URL is a bearer credential** — anyone
    holding it can post into the channel. The literal key defaults to None and
    the webapp says it is stored in plaintext; env is the intended route.
    """
    literal = str(notif.get("discord_webhook_url") or "").strip()
    if literal:
        return literal
    env = _env_name(notif, "discord_webhook_url_env", DEFAULT_WEBHOOK_ENV)
    return os.environ.get(env, "").strip()


def enabled(notif: Mapping[str, Any]) -> bool:
    return notify_switch(notif, "discord_enabled", default=False)


def credentials(notif: Mapping[str, Any]) -> str:
    return _resolve_webhook_url(notif)


def missing_credentials_reason(notif: Mapping[str, Any]) -> str:
    if _resolve_webhook_url(notif):
        return ""
    env = _env_name(notif, "discord_webhook_url_env", DEFAULT_WEBHOOK_ENV)
    return f"no webhook URL (set notifications.discord_webhook_url or ${env})"


def _webhook_fingerprint(url: str) -> str:
    """A stable, non-reversible id for a webhook URL.

    The cache sidecar records which webhook a thread belongs to, so a changed
    webhook does not reuse a thread in a channel it can no longer reach. Storing
    the URL itself would write a bearer credential into the experiment directory,
    which is the one thing this backend is trying to avoid — so it stores a
    digest instead.
    """
    return hashlib.sha256(url.encode()).hexdigest()[:32]


# ---------------------------------------------------------------------------
# Rendering (Markdown)
# ---------------------------------------------------------------------------


def _code(text: str) -> str:
    """Render *text* as an inline code span, safely.

    A value carrying a backtick would otherwise close the span early and let the
    rest of a path render as markup. There is no escape for a backtick inside an
    inline span, so the character is replaced.
    """
    return "`" + text.replace("`", "'") + "`"


def _md(text: str) -> str:
    """Escape the Markdown control characters Discord acts on in plain text."""
    out = []
    for ch in text:
        if ch in "\\*_~`|>":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def render_stage(message: StageMessage) -> str:
    """Render the stage notification as Discord Markdown.

    Same line order as the Telegram renderer — the structure is the contract, the
    markup is the backend's.
    """
    lines = [f"**{_md(message.header)}**", message.status]
    if message.body:
        lines.append(_md(message.body))
    if message.params:
        lines.append("")
        lines.append("⚙️ **Parameters**")
        for label, value in message.params:
            lines.append(f"• {_md(label)}: {_code(value)}")
    if message.paths:
        lines.append("")
        lines.append("📁 **Output**")
        for label, path_str in message.paths:
            lines.append(f"• {_md(label)}: {_code(path_str)}")
    return "\n".join(lines)


def render_intro(intro: IntroMessage) -> str:
    lines = [f"🧪 **{_md(intro.title)}**"]
    for label, value, code in intro.fields:
        rendered = _code(value) if code else _md(value)
        lines.append(f"• **{_md(label)}**: {rendered}")
    lines.append("")
    lines.append(f"🕒 {_md(intro.timestamp)}")
    return "\n".join(lines)


def _chunk_content(text: str, limit: int = _MAX_CONTENT) -> list[str]:
    """Discord's content split — the shared line-based chunker at Discord's limit.

    Markdown survives an arbitrary cut (an unbalanced ``**`` renders as literal
    asterisks), so this needs no seam repair; Telegram's HTML does, which is why
    the shared helper does the splitting and each backend owns its markup.
    """
    return chunk_on_lines(text, limit)


# ---------------------------------------------------------------------------
# HTTP with rate-limit backoff
# ---------------------------------------------------------------------------


def _retry_after_seconds(exc: urllib.error.HTTPError) -> float:
    """Read a 429's ``retry_after`` from the body, falling back to the header.

    Discord answers a rate limit with a JSON body carrying ``retry_after`` in
    seconds (a float). ``_urlopen`` captured the body before closing it, so it is
    read from there (``captured_error_body``).
    """
    delay = 1.0
    try:
        payload = json.loads(captured_error_body(exc) or b"{}")
        if isinstance(payload, Mapping) and payload.get("retry_after") is not None:
            delay = float(payload["retry_after"])
    except (ValueError, TypeError, OSError):
        header = exc.headers.get("Retry-After") if exc.headers else None
        try:
            delay = float(header) if header else 1.0
        except (TypeError, ValueError):
            delay = 1.0
    return max(0.0, min(delay, _MAX_RETRY_SLEEP_S))


def _execute(
    url: str,
    payload: Mapping[str, Any],
    files: Mapping[str, Path] | None = None,
    *,
    timeout: int = _TIMEOUT,
) -> dict[str, Any]:
    """POST one webhook execute, honouring 429 ``retry_after``.

    Raises :class:`_DefinitiveError` on any other 4xx (the request is wrong and
    will stay wrong) and :class:`_TransientError` on 5xx, exhausted retries, or a
    network failure. Returns the parsed response body, which is only non-empty
    when the caller asked for ``?wait=true``.
    """
    for attempt in range(_MAX_RETRIES + 1):
        if files:
            fields = {"payload_json": json.dumps(dict(payload))}
            data, content_type = _multipart_body(fields, files)
            headers = {"Content-Type": content_type}
        else:
            data = json.dumps(dict(payload)).encode()
            headers = {"Content-Type": "application/json"}
        # Discord's own UA FORM (``DiscordBot (url, version)``) through the shared
        # header door, and the shared `_urlopen`, which captures the error body
        # before closing it — so a refusal's reason reaches the log instead of a
        # bare "HTTP 400".
        req = urllib.request.Request(
            url, data=data,
            headers=_with_default_headers(dict(headers, **{"User-Agent": _USER_AGENT})),
            method="POST",
        )
        try:
            with _urlopen(req, timeout) as response:
                raw = response.read()
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                delay = _retry_after_seconds(exc)
                if attempt >= _MAX_RETRIES:
                    raise _TransientError("rate limited; retries exhausted") from exc
                log.debug("Discord rate limited; sleeping %.2fs then retrying.", delay)
                time.sleep(delay)
                continue
            code, reason = exc.code, describe_http_error(exc)
            if code in (401, 403, 404):
                raise _RejectedError(reason) from exc
            if 400 <= code < 500:
                raise _DefinitiveError(reason) from exc
            raise _TransientError(reason) from exc
        except Exception as exc:
            raise _TransientError(str(exc)) from exc
    else:  # pragma: no cover - the loop always breaks or raises
        raise _TransientError("retries exhausted")
    try:
        parsed = json.loads(raw or b"{}")
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _with_query(url: str, **params: str) -> str:
    import urllib.parse

    parts = urllib.parse.urlsplit(url)
    query = dict(urllib.parse.parse_qsl(parts.query))
    query.update({k: v for k, v in params.items() if v})
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


# ---------------------------------------------------------------------------
# Threads
# ---------------------------------------------------------------------------


def _parent_channel_id(url: str) -> str:
    """Return the webhook's own channel id, or "" if it cannot be read.

    A bare GET on a webhook URL returns the webhook object. Its ``channel_id`` is
    the PARENT — the forum channel the webhook posts into — which is what makes
    the guard in :func:`_thread_id_from_execute` possible.
    """
    try:
        obj = _get_json(url, timeout=_TIMEOUT, headers={"User-Agent": _USER_AGENT})
    except Exception:
        log.debug("Could not read the Discord webhook object.", exc_info=True)
        return ""
    return str(obj.get("channel_id") or "").strip()


def _thread_id_from_execute(response: Mapping[str, Any], parent_id: str) -> str:
    """Extract the created thread's id from a ``thread_name`` execute response.

    ``channel_id`` on the returned message is documented only as "the channel the
    message was sent in"; for a ``thread_name`` execute that is the new thread.
    This refuses to believe it when it equals the webhook's own channel — that
    would mean no thread was created, and caching the parent id would post every
    experiment into the forum root while looking like it worked.
    """
    channel_id = str(response.get("channel_id") or "").strip()
    if not channel_id:
        return ""
    if parent_id and channel_id == parent_id:
        log.debug(
            "Discord thread_name execute returned the parent channel id; "
            "no thread was created."
        )
        return ""
    return channel_id


def resolve_topic_routing(
    config: Mapping[str, Any], notif: Mapping[str, Any], webhook_url: str
) -> tuple[str | None, _TopicRouting]:
    """Resolve where this experiment's notifications should go.

    Returns ``(thread_id, routing)``. Creates the forum post on first use, caches
    it in ``<source>/.friendchip/discord_thread.json``, and sends the one-time
    intro into it. Never raises.

    Same three-way decision as Telegram, with one new definitive cause: a webhook
    on a plain text channel cannot create threads at all, which Discord answers
    with a 4xx → ``GENERAL``. A 5xx or an exhausted rate-limit retry is transient
    → ``SKIP``, so a blip never duplicates a message into both the thread and the
    channel root.
    """
    if not notify_switch(notif, "discord_threads", default=False):
        return None, _TopicRouting.GENERAL
    source_dir = _resolve_source_dir(config)
    if source_dir is None:
        return None, _TopicRouting.GENERAL
    sidecar = source_dir / ".friendchip" / "discord_thread.json"
    fingerprint = _webhook_fingerprint(webhook_url)

    try:
        cached = json.loads(sidecar.read_text())
        if str(cached.get("webhook")) == fingerprint:
            thread_id = str(cached.get("thread_id") or "").strip()
            if thread_id:
                return thread_id, _TopicRouting.TOPIC
            # A remembered DEFINITIVE refusal. Without this every later stage
            # retries the create, and in the parent-id case below that means
            # re-posting the intro into the channel root once per stage.
            if cached.get("threads_unavailable"):
                return None, _TopicRouting.GENERAL
    except (OSError, ValueError, TypeError):
        pass

    name = _experiment_topic_name(config)[:_MAX_THREAD_NAME]
    parent_id = _parent_channel_id(webhook_url)
    try:
        response = _execute(
            _with_query(webhook_url, wait="true"),
            {
                "thread_name": name,
                "content": render_intro(_build_intro(config)),
            },
            timeout=_THREAD_CREATE_TIMEOUT,
        )
    except _DefinitiveError as exc:
        # The webhook's channel is not a forum/media channel (or the webhook was
        # deleted). Threads are impossible here, so the channel root is the
        # correct, only home — and retrying cannot change that.
        log.debug("Discord thread creation rejected (%s); posting to the channel root.", exc)
        _remember_threads_unavailable(sidecar, fingerprint)
        return None, _TopicRouting.GENERAL
    except _RejectedError as exc:
        # Says nothing about the channel, so it must NOT be remembered as a
        # channel refusal. Skip this message; the next stage tries again.
        log.warning(
            "Discord refused the request (%s) — check the webhook URL is current. "
            "Not caching this as a channel refusal.", exc,
        )
        return None, _TopicRouting.SKIP
    except _TransientError as exc:
        log.debug("Discord thread creation failed transiently (%s); skipping.", exc)
        return None, _TopicRouting.SKIP

    thread_id = _thread_id_from_execute(response, parent_id)
    if not thread_id:
        # A 200 that produced no thread — the same shape as Telegram's ok:false.
        # Definitive: post to the channel root. The intro already landed there,
        # which is exactly why this must be remembered: without the negative
        # cache the intro would be re-posted once per stage.
        log.debug("Discord execute returned no thread id; posting to the channel root.")
        _remember_threads_unavailable(sidecar, fingerprint)
        return None, _TopicRouting.GENERAL
    try:
        from friendchip.config.store import save_json_atomic

        save_json_atomic(
            sidecar, {"webhook": fingerprint, "thread_id": thread_id, "name": name}
        )
    except Exception:
        log.debug("Could not cache the Discord thread id.", exc_info=True)
    # Unlike Telegram, the intro is not a second call: it IS the content of the
    # message that creates the forum post (a forum post cannot be empty), so it
    # has already been sent by the execute above.
    return thread_id, _TopicRouting.TOPIC


def _remember_threads_unavailable(sidecar: Path, fingerprint: str) -> None:
    """Record that this webhook's channel cannot host threads. Best-effort."""
    try:
        from friendchip.config.store import save_json_atomic

        save_json_atomic(
            sidecar,
            {"webhook": fingerprint, "thread_id": None, "threads_unavailable": True},
        )
    except Exception:
        log.debug("Could not cache the Discord thread refusal.", exc_info=True)


def _build_intro(config: Mapping[str, Any]) -> IntroMessage:
    from ._common import _build_intro_message

    return _build_intro_message(config)


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------


def send(
    text: str, plots: list[Path], *, webhook_url: str, thread_id: str | None
) -> None:
    """Send the stage message and any plots.

    Long text is split across messages (Discord rejects >2000 chars outright);
    attachments go up to ten per POST, so a plot-heavy stage costs one request
    per batch rather than one per figure. The summary rides on the first message;
    later batches are sent content-less, exactly as the Telegram path does.
    """
    url = _with_query(webhook_url, thread_id=thread_id or "")
    chunks = _chunk_content(text)

    if not plots:
        for chunk in chunks:
            _execute(url, {"content": chunk})
        return

    # Any overflow chunks go first as plain messages, so the batch below carries
    # a content field that is certainly within the limit.
    for chunk in chunks[:-1]:
        _execute(url, {"content": chunk})
    trailing = chunks[-1] if chunks else ""

    batches = [
        plots[i : i + _MAX_ATTACHMENTS]
        for i in range(0, len(plots), _MAX_ATTACHMENTS)
    ]
    for batch_index, batch in enumerate(batches):
        payload: dict[str, Any] = {
            "attachments": [
                {"id": i, "filename": p.name} for i, p in enumerate(batch)
            ]
        }
        if batch_index == 0 and trailing:
            payload["content"] = trailing
        files = {f"files[{i}]": p for i, p in enumerate(batch)}
        _execute(url, payload, files, timeout=_UPLOAD_TIMEOUT)


# ---------------------------------------------------------------------------
# Live probe
# ---------------------------------------------------------------------------


def probe(config: Mapping[str, Any], notif: Mapping[str, Any]) -> LiveProbe:
    """Ask Discord whether this webhook works. Never raises.

    This is the exact request that was failing 100% of the time while 41 unit
    tests passed: a bare GET on the webhook URL, refused by Cloudflare with
    ``403, error code: 1010`` for its User-Agent before the API saw it. Probing it
    is therefore not a formality — it is the check that would have caught the
    shipped defect on the first run.

    It also reads the channel TYPE, because a webhook on a plain text channel
    cannot host per-experiment threads and the only other way to find that out is
    to watch the first thread creation quietly fall back to the channel root.
    """
    url = credentials(notif)
    reason = missing_credentials_reason(notif)
    if reason:
        return LiveProbe(NAME, skipped=reason)

    checks: list[ProbeCheck] = []
    try:
        obj = _get_json(url, timeout=_TIMEOUT, headers={"User-Agent": _USER_AGENT})
    except Exception as exc:  # noqa: BLE001 - probe
        return LiveProbe(NAME, [ProbeCheck("webhook reachable", False,
                                           describe_http_error(exc))])
    name = str(obj.get("name") or "?")
    channel_id = str(obj.get("channel_id") or "").strip()
    if channel_id:
        checks.append(ProbeCheck("webhook reachable", True,
                                 f"{name!r} -> channel {channel_id}"))
    else:
        checks.append(ProbeCheck(
            "webhook reachable", False,
            f"HTTP 200 but the response carries no channel_id: {obj!r}"[:200],
        ))
        return LiveProbe(NAME, checks)

    # `obj["type"]` is the WEBHOOK type (1=Incoming, 2=Channel Follower,
    # 3=Application), NOT the channel's — a webhook TOKEN cannot fetch the channel
    # type (`GET /channels/{id}` needs a bot token), so thread support is not
    # answerable here and the probe says so.
    webhook_type = obj.get("type")
    checks.append(ProbeCheck(
        "webhook is an Incoming webhook", webhook_type == 1,
        "type 1 (Incoming)" if webhook_type == 1 else
        f"type {webhook_type!r} — a Channel Follower (2) or Application (3) "
        "webhook does not accept the payloads FriendChip sends",
    ))

    # Read exactly as the send path reads it (`notify_switch`): an absent
    # key is OFF there, so a probe that defaulted it to ON would report a fault
    # against behaviour that is not going to happen.
    if notify_switch(notif, "discord_threads", default=False):
        checks.append(_thread_capability_check(config, url))
    return LiveProbe(NAME, checks)


def _thread_capability_check(config: Mapping[str, Any], url: str) -> ProbeCheck:
    """What the RUNTIME has already learned about threads on this webhook.

    Not a prediction — a report. `resolve_topic_routing` finds out whether the
    channel can host a thread by TRYING, and caches a definitive refusal in
    `<source>/.friendchip/discord_thread.json`. That verdict is measured; the
    channel type is not readable from a webhook at all. Re-deriving the gate in a
    reader is how a refused capability gets believed, so this EXPLAINS the
    runner's own record instead of second-guessing it.
    """
    source_dir = _resolve_source_dir(config)
    if source_dir is None:
        return ProbeCheck(
            "per-experiment threads", True,
            "not determinable here — this config names no experiment directory, "
            "so there is no cached verdict to read", advisory=True,
        )
    sidecar = source_dir / ".friendchip" / "discord_thread.json"
    try:
        cached = json.loads(sidecar.read_text())
    except (OSError, ValueError):
        return ProbeCheck(
            "per-experiment threads", True,
            "not yet attempted for this experiment — the first stage that "
            "notifies will try to create a forum post and cache the outcome. "
            "Whether a channel can host threads cannot be read from a webhook.",
            advisory=True,
        )
    if str(cached.get("webhook")) != _webhook_fingerprint(url):
        return ProbeCheck(
            "per-experiment threads", True,
            "the cached verdict belongs to a different webhook; it will be "
            "re-tried on the next notification", advisory=True,
        )
    thread_id = str(cached.get("thread_id") or "").strip()
    if thread_id:
        return ProbeCheck("per-experiment threads", True, f"thread {thread_id}")
    return ProbeCheck(
        "per-experiment threads", False,
        "Discord refused thread creation for this channel, so every experiment "
        "posts to the channel root. Move the webhook to a FORUM or MEDIA channel "
        "and delete .friendchip/discord_thread.json, or set discord_threads=false "
        "so the config states what actually happens.",
        advisory=True,
    )
