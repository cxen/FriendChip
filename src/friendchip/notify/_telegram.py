"""The Telegram notification backend — the original, and still the default.

Rendering here must stay byte-identical to what this module produced before the
backend seam went in: the message text is HTML with a fixed line order, and
the maintainers' test suite asserts on it line by line.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import urllib.error
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ._common import (
    IntroMessage,
    LiveProbe,
    ProbeCheck,
    StageMessage,
    _env_name,
    _experiment_topic_name,
    _get_json,
    _post_json,
    _post_multipart,
    _resolve_source_dir,
    _TopicRouting,
    _urlopen,
    _with_default_headers,
    captured_error_body,
    describe_http_error,
)
from ._switches import notify_switch

_TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"
DEFAULT_TOKEN_ENV = "FRIENDCHIP_TELEGRAM_TOKEN"
DEFAULT_CHAT_ID_ENV = "FRIENDCHIP_TELEGRAM_CHAT_ID"
_MAX_PHOTOS = 10  # Telegram sendMediaGroup limit — max photos per batch
# Topic creation is the one fragile call: it only fires once per experiment and,
# under the lazy path, fires right as a heavy stage finishes (box saturated, SMB
# busy) — a 5 s round-trip to api.telegram.org can time out there and silently
# drop the experiment into the General thread. Pre-creating it at stage start
# (ensure_experiment_topic) moves it to a calm moment; the longer timeout gives
# the create call headroom for the times it still lands under load.
_TOPIC_CREATE_TIMEOUT = 15

log = logging.getLogger(__name__)

NAME = "telegram"


def _telegram_url(token: str, method: str) -> str:
    return _TELEGRAM_API.format(token=token, method=method)


def _html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _resolve_token(notif: Mapping[str, Any]) -> str:
    """Return bot token from env var, or empty string if not configured."""
    token_env = _env_name(notif, "telegram_bot_token_env", DEFAULT_TOKEN_ENV)
    return os.environ.get(token_env, "").strip()


def _resolve_chat_id(notif: Mapping[str, Any]) -> str:
    """Return chat id from config if set, else from FRIENDCHIP_TELEGRAM_CHAT_ID.

    Like the bot token, the id can live only in the shell profile and never in a
    committed config — leave ``telegram_chat_id`` unset to use the env var.
    """
    literal = str(notif.get("telegram_chat_id") or "").strip()
    if literal:
        return literal
    chat_id_env = _env_name(notif, "telegram_chat_id_env", DEFAULT_CHAT_ID_ENV)
    return os.environ.get(chat_id_env, "").strip()


def enabled(notif: Mapping[str, Any]) -> bool:
    return notify_switch(notif, "telegram_enabled", default=False)


def credentials(notif: Mapping[str, Any]) -> tuple[str, str]:
    """Return ``(token, chat_id)``; either may be empty when unconfigured."""
    return _resolve_token(notif), _resolve_chat_id(notif)


def missing_credentials_reason(notif: Mapping[str, Any]) -> str:
    token, chat_id = credentials(notif)
    if not chat_id:
        chat_env = _env_name(notif, "telegram_chat_id_env", DEFAULT_CHAT_ID_ENV)
        return f"no chat id (set notifications.telegram_chat_id or ${chat_env})"
    if not token:
        token_env = _env_name(notif, "telegram_bot_token_env", DEFAULT_TOKEN_ENV)
        return f"no bot token (set ${token_env})"
    return ""


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_stage(message: StageMessage) -> str:
    """Render the stage notification as Telegram HTML.

    The line order is part of the contract (params before paths); the escaping is
    applied here rather than at build time so the same structured message can be
    rendered as Markdown by another backend.
    """
    lines = [f"<b>{_html(message.header)}</b>", message.status]
    if message.body:
        lines.append(_html(message.body))
    if message.params:
        lines.append("")
        lines.append("⚙️ <b>Parameters</b>")
        for label, value in message.params:
            lines.append(f"• {_html(label)}: <code>{_html(value)}</code>")
    if message.paths:
        lines.append("")
        lines.append("📁 <b>Output</b>")
        for label, path_str in message.paths:
            lines.append(f"• {_html(label)}: <code>{_html(path_str)}</code>")
    return "\n".join(lines)


def render_intro(intro: IntroMessage) -> str:
    """Render the one-time thread intro as Telegram HTML."""
    lines = [f"🧪 <b>{_html(intro.title)}</b>"]
    for label, value, code in intro.fields:
        rendered = f"<code>{_html(value)}</code>" if code else _html(value)
        lines.append(f"• <b>{_html(label)}</b>: {rendered}")
    lines.append("")
    lines.append(f"🕒 {_html(intro.timestamp)}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


def _retry_after_hint(exc: Any) -> str:
    """``retry_after`` from a 429, for the log line only — never for a decision.

    Telegram carries it in ``parameters.retry_after`` of the JSON body and also,
    usually, in a ``Retry-After`` header. Reading it is best-effort: the routing
    verdict is SKIP either way, so a body this cannot parse must not change what
    happens, only what the log says.
    """
    with contextlib.suppress(Exception):
        header = exc.headers.get("Retry-After")
        if header:
            return str(header)
    with contextlib.suppress(Exception):
        # The body `_urlopen` captured before it closed the response; a live
        # `exc.read()` here always failed on the closed file.
        payload = json.loads(captured_error_body(exc).decode("utf-8", "replace"))
        params = payload.get("parameters")
        if isinstance(params, Mapping) and params.get("retry_after") is not None:
            return str(params["retry_after"])
    return "unknown"


def resolve_topic_routing(
    config: Mapping[str, Any], notif: Mapping[str, Any], token: str, chat_id: str
) -> tuple[int | None, _TopicRouting]:
    """Resolve where this experiment's notifications should go.

    Returns ``(thread_id, routing)`` (see :class:`_TopicRouting`). Creates the
    forum topic on first use, caches it in
    ``<source>/.friendchip/telegram_topic.json``, and sends the one-time intro
    message into the freshly created topic. Never raises.

    The key distinction (the fix for "messages land in *both* the topic and
    General") is between a *transient* create failure and a *definitive* one:

    * transient (timeout / network blip / HTTP 5xx) → ``SKIP``: the chat may well
      be a forum and the topic may already exist, so misfiling into General would
      duplicate; drop this one message and let the next stage resolve the cache.
    * definitive (HTTP 4xx, or an ``ok:false`` create response) → ``GENERAL``:
      the chat is genuinely not a forum / the bot can't manage topics, so topics
      are impossible here and General is the correct, only home.
    """
    if not notify_switch(notif, "telegram_topics", default=False):
        return None, _TopicRouting.GENERAL
    source_dir = _resolve_source_dir(config)
    if source_dir is None:
        # Topics requested but we can't locate the experiment dir to cache the
        # topic id — topics are unusable for this config, so General is correct
        # (there is no competing topic, hence no duplication).
        return None, _TopicRouting.GENERAL
    sidecar = source_dir / ".friendchip" / "telegram_topic.json"

    # Reuse a cached topic, but only if it belongs to the current chat.
    try:
        cached = json.loads(sidecar.read_text())
        if str(cached.get("chat_id")) == str(chat_id) and isinstance(
            cached.get("message_thread_id"), int
        ):
            return cached["message_thread_id"], _TopicRouting.TOPIC
    except (OSError, ValueError, TypeError):
        pass

    name = _experiment_topic_name(config)
    try:
        response = _post_json(
            _telegram_url(token, "createForumTopic"),
            {"chat_id": chat_id, "name": name},
            timeout=_TOPIC_CREATE_TIMEOUT,
        )
    except urllib.error.HTTPError as exc:
        # 429 is FLOOD CONTROL, not an answer about this chat. It lives in the 4xx
        # range but says nothing about whether the chat is a forum — Telegram even
        # supplies `retry_after` for it
        # (https://core.telegram.org/bots/api#responseparameters). Classifying it
        # as definitive sent the stage's root message to General and CACHED
        # nothing, so a later successful create put the following stages in the
        # topic: the experiment split across a root message and a topic, which is
        # the exact outcome `_TopicRouting` exists to prevent. Discord already
        # treats exhausted 429 retries as transient SKIP; this is the same rule.
        if exc.code == 429:
            log.debug(
                "createForumTopic rate-limited (HTTP 429, retry_after=%s); "
                "skipping — a rate limit is not a channel verdict.",
                _retry_after_hint(exc),
            )
            return None, _TopicRouting.SKIP
        # Telegram returns HTTP 400 when the chat is not a forum / topics are not
        # enabled for the bot — a *definitive* answer: topics are impossible here,
        # so post to General. A 5xx is the server's transient fault → SKIP (don't
        # misfile; retry next stage).
        if 400 <= exc.code < 500:
            log.debug("createForumTopic rejected (HTTP %s); posting to General.", exc.code)
            return None, _TopicRouting.GENERAL
        log.debug("createForumTopic HTTP %s (transient); skipping General fallback.", exc.code)
        return None, _TopicRouting.SKIP
    except Exception:
        # urlopen raises URLError/timeout/OSError on a network blip. The chat may
        # be a forum whose topic already exists, so misfiling to General would
        # duplicate — skip this one message; pre-create caches it for next stage.
        log.debug("createForumTopic request failed (transient); skipping.", exc_info=True)
        return None, _TopicRouting.SKIP
    topic = response.get("result")
    thread_id = topic.get("message_thread_id") if isinstance(topic, Mapping) else None
    if not isinstance(thread_id, int):
        # An ``ok:false`` 200 response — Telegram rejected the create (not a forum
        # supergroup, or the bot lacks can_manage_topics). Definitive → General.
        log.debug("createForumTopic returned no thread id; posting to General.")
        return None, _TopicRouting.GENERAL
    try:
        from friendchip.config.store import save_json_atomic

        save_json_atomic(
            sidecar,
            {"chat_id": chat_id, "message_thread_id": thread_id, "name": name},
        )
    except Exception:
        log.debug("Could not cache Telegram topic id.", exc_info=True)
    # Topic just created — announce it once with the experiment's details, before
    # any stage result lands. Fires only here (the cache-miss create path), so a
    # cached-topic reuse never re-sends it.
    send_intro(config, token, chat_id, thread_id)
    return thread_id, _TopicRouting.TOPIC


def send_intro(
    config: Mapping[str, Any], token: str, chat_id: str, thread_id: int
) -> None:
    """Post the one-time experiment-info message into a freshly created topic.

    Best-effort: a failure here must never block topic creation or a stage, so it
    swallows everything (the topic and its cache are already in place).
    """
    from ._common import _build_intro_message

    try:
        # Bounded like any other send: an experiment with many fields can pass
        # 4096, and the intro is the one message that establishes the topic.
        for chunk in _chunk_html(render_intro(_build_intro_message(config)), _MAX_TEXT):
            _post_json(
                _telegram_url(token, "sendMessage"),
                {
                    "chat_id": chat_id,
                    "text": chunk,
                    "parse_mode": "HTML",
                    "message_thread_id": thread_id,
                },
            )
    except Exception:
        log.debug("Could not send Telegram topic intro message.", exc_info=True)


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------


#: Telegram's limits, from the Bot API (checked 2026-09-11). A message over the
#: first, or a caption over the second, is REJECTED — not truncated — so an
#: unbounded send loses the whole notification.
#: https://core.telegram.org/bots/api#sendmessage
_MAX_TEXT = 4096
#: https://core.telegram.org/bots/api#sendphoto, #inputmediaphoto. Note it is
#: measured after entity parsing, so the HTML tags do not count toward it; this
#: bounds the raw string, which is the conservative direction.
_MAX_CAPTION = 1024

#: Tags `render_stage` / `render_intro` emit. Telegram accepts a small fixed set
#: and no attributes, so matching a bare name is enough.
_TAG_RE = re.compile(r"<(/?)([a-zA-Z]+)>")


def _open_tags(fragment: str) -> list[str]:
    """Tag names left unclosed at the end of *fragment*, outermost first."""
    stack: list[str] = []
    for closing, name in _TAG_RE.findall(fragment):
        if closing:
            if stack and stack[-1] == name:
                stack.pop()
        else:
            stack.append(name)
    return stack


def _chunk_html(text: str, limit: int) -> list[str]:
    """Split Telegram HTML into sendable chunks, repairing the seams.

    The split itself is the shared line-based one. What is Telegram-specific is
    that the markup must survive it: a chunk ending inside `<code>…` is INVALID
    HTML, and Telegram answers invalid markup with a 400 — so a naive split
    turns "the message is too long" into "the message is rejected", which is the
    same lost notification by another route. Each chunk therefore closes whatever
    it left open, and the next one reopens it.

    `render_stage` keeps every tag on one line, so a seam lands mid-tag only when
    a single line (a very long output path inside `<code>`) exceeds the limit on
    its own — rare, and exactly the case that must not lose the message.

    The repair is applied with the limit reduced by the repair's own cost, so a
    chunk cannot overflow by being fixed.
    """
    from ._common import chunk_on_lines

    if len(text) <= limit:
        return [text]
    # Worst-case seam cost: the closing run at the end of a chunk plus the
    # reopening run at the start of the next. Derived from the tags actually
    # open, not guessed.
    deepest = max(
        (len(_open_tags(text[:i])) for i in range(0, len(text), max(1, limit // 4))),
        default=0,
    )
    # `</code>` is the longest tag in the vocabulary; two runs of `deepest` of
    # them is the bound on what the repair can add to one chunk.
    reserve = 2 * deepest * len("</code>")
    chunks = chunk_on_lines(text, max(1, limit - reserve))

    repaired: list[str] = []
    carried: list[str] = []
    for chunk in chunks:
        body = "".join(f"<{name}>" for name in carried) + chunk
        still_open = _open_tags(body)
        body += "".join(f"</{name}>" for name in reversed(still_open))
        repaired.append(body)
        carried = still_open
    return repaired



class BatchesFailed(RuntimeError):
    """Some photo batches were refused; the others were still sent."""


def send(
    text: str,
    plots: list[Path],
    *,
    token: str,
    chat_id: str,
    thread_id: int | None,
) -> None:
    """Send the stage message and any plots.

    A single plot uses sendPhoto; two or more use sendMediaGroup. More than
    ``_MAX_PHOTOS`` plots are split into successive batches so none are dropped
    (Telegram caps a media group at 10).

    **The summary rides as a caption only while it fits one.** A caption is capped
    at 1024 characters against a message's 4096, and Telegram REJECTS an over-long
    one rather than truncating it — so a stage summary that sends perfectly well
    as text failed the moment a plot was attached to it, and because the first
    failed upload raises out of the batch loop, every later batch was lost with
    it. A summary past the caption limit is therefore sent as its own message
    FIRST and the photos follow caption-less, which is also the order a reader
    wants. Nothing is truncated on either path.
    """
    thread_json = {"message_thread_id": thread_id} if thread_id else {}
    thread_field = {"message_thread_id": str(thread_id)} if thread_id else {}

    def _send_text(body: str) -> None:
        for chunk in _chunk_html(body, _MAX_TEXT):
            _post_json(
                _telegram_url(token, "sendMessage"),
                {
                    "chat_id": chat_id,
                    "text": chunk,
                    "parse_mode": "HTML",
                    **thread_json,
                },
            )

    if not plots:
        _send_text(text)
        return

    caption_text: str | None = text
    if len(text) > _MAX_CAPTION:
        _send_text(text)
        caption_text = None

    # Split into batches of at most _MAX_PHOTOS so every plot is sent —
    # Telegram's sendMediaGroup takes at most 10 items, and truncating to
    # the first 10 silently dropped the rest for plot-heavy stages
    # (single_cell, growth_radius). The stage summary rides as the caption
    # on the very first photo; later batches are sent caption-less (the
    # summary already landed in the same topic).
    #
    # A refused batch no longer aborts the rest: one 400 used to drop every later
    # batch in silence, which is exactly what the batching exists to prevent. The
    # remaining batches are sent and the failure is raised at the end, naming how
    # many went through and Telegram's own reason — "sent" must not be
    # able to mean "sent some of it".
    batches = [plots[i : i + _MAX_PHOTOS] for i in range(0, len(plots), _MAX_PHOTOS)]
    failures: list[tuple[int, BaseException]] = []
    for batch_index, batch in enumerate(batches):
        try:
            _send_batch(batch, caption_text if batch_index == 0 else None,
                        token=token, chat_id=chat_id, thread_field=thread_field)
        except (urllib.error.URLError, OSError) as exc:
            failures.append((batch_index, exc))
    if failures:
        first_index, first = failures[0]
        raise BatchesFailed(
            f"{len(failures)} of {len(batches)} photo batch(es) refused "
            f"({len(batches) - len(failures)} sent); first was batch "
            f"{first_index + 1}: {describe_http_error(first)}"
        ) from first


def _send_batch(
    batch: list[Path],
    caption: str | None,
    *,
    token: str,
    chat_id: str,
    thread_field: dict[str, str],
) -> None:
    """One sendPhoto (a single plot) or sendMediaGroup (two to ten)."""
    if len(batch) == 1:
        fields = {"chat_id": chat_id, **thread_field}
        if caption is not None:
            fields |= {"caption": caption, "parse_mode": "HTML"}
        _post_multipart(
            _telegram_url(token, "sendPhoto"), fields, {"photo": batch[0]}
        )
    else:
        media_items = [
            {
                "type": "photo",
                "media": f"attach://photo{i}",
                **(
                    {"caption": caption, "parse_mode": "HTML"}
                    if i == 0 and caption is not None
                    else {}
                ),
            }
            for i, _ in enumerate(batch)
        ]
        files = {f"photo{i}": p for i, p in enumerate(batch)}
        _post_multipart(
            _telegram_url(token, "sendMediaGroup"),
            {
                "chat_id": chat_id,
                "media": json.dumps(media_items),
                **thread_field,
            },
            files,
        )


def fetch_telegram_updates(token: str) -> dict[str, Any]:
    """Call Telegram getUpdates. Returns the parsed JSON response."""
    import urllib.request

    req = urllib.request.Request(
        _telegram_url(token, "getUpdates"), headers=_with_default_headers()
    )
    with _urlopen(req, 10) as response:
        return json.loads(response.read())


# ---------------------------------------------------------------------------
# Live probe
# ---------------------------------------------------------------------------


def probe(config: Mapping[str, Any], notif: Mapping[str, Any]) -> LiveProbe:
    """Ask the real API whether this configuration works. Never raises.

    Telegram has the same mock blind spot Discord was caught by; it has simply
    never been caught, because it was written against a live bot years ago and
    has not structurally changed since. That is luck, not cover — so it is probed
    on the same terms.

    ``getMe`` proves the token; ``getChat`` proves the chat exists, that the bot
    can see it, and whether it is a forum — the last of which decides whether
    per-experiment topics can work at all, and is otherwise only discovered when
    the first topic creation quietly falls back to General.
    """
    token, chat_id = credentials(notif)
    reason = missing_credentials_reason(notif)
    if reason:
        return LiveProbe(NAME, skipped=reason)

    checks: list[ProbeCheck] = []
    try:
        me = _get_json(_telegram_url(token, "getMe"), timeout=10)
    except Exception as exc:  # noqa: BLE001 - probe
        return LiveProbe(NAME, [ProbeCheck("token accepted (getMe)", False,
                                           describe_http_error(exc))])
    if me.get("ok") and isinstance(me.get("result"), Mapping):
        username = str(me["result"].get("username") or "?")
        checks.append(ProbeCheck("token accepted (getMe)", True, f"bot @{username}"))
    else:
        # A 200 whose body says ok:false is the shape a mock never produces,
        # because a mock returns whatever the test handed it.
        checks.append(ProbeCheck(
            "token accepted (getMe)", False,
            f"HTTP 200 but ok={me.get('ok')!r} description={me.get('description')!r}",
        ))
        return LiveProbe(NAME, checks)

    try:
        chat = _get_json(
            _telegram_url(token, "getChat") + f"?chat_id={chat_id}", timeout=10
        )
    except Exception as exc:  # noqa: BLE001 - probe
        checks.append(ProbeCheck("chat reachable (getChat)", False,
                                 describe_http_error(exc)))
        return LiveProbe(NAME, checks)
    result = chat.get("result")
    if chat.get("ok") and isinstance(result, Mapping):
        title = str(result.get("title") or result.get("username") or chat_id)
        checks.append(ProbeCheck("chat reachable (getChat)", True, f"{title!r}"))
        # Read exactly as the send path reads it (`notify_switch`): an
        # absent key is OFF there, so a probe that defaulted it to ON would report
        # a fault against behaviour that is not going to happen.
        checks.append(_topic_capability_check(
            want_topics=notify_switch(notif, "telegram_topics", default=False),
            chat_type=str(result.get("type") or ""),
            is_forum=bool(result.get("is_forum")),
        ))
    else:
        checks.append(ProbeCheck(
            "chat reachable (getChat)", False,
            f"ok={chat.get('ok')!r} description={chat.get('description')!r}",
        ))
    return LiveProbe(NAME, checks)


def _topic_capability_check(
    *, want_topics: bool, chat_type: str, is_forum: bool
) -> ProbeCheck:
    """Explain what the SEND path will do about topics in this chat.

    Topics off: nothing to say. A private chat: topics do not exist there, the send path
    posts to the chat itself, and that is the destination, so no warning. A group or
    supergroup that is not a forum with topics on: an advisory, since config and outcome
    disagree. Explains the send path's decision, never re-derives it.

    """
    if not want_topics:
        return ProbeCheck("per-experiment topics", True,
                          "topics are off, so this does not apply")
    if is_forum:
        return ProbeCheck("per-experiment topics", True, "chat is a forum")
    if chat_type == "private":
        return ProbeCheck(
            "per-experiment topics", True,
            "this is a bot DM, which has no topics — stage messages go to the "
            "conversation itself. Normal for a DM setup; nothing is lost. Set "
            "telegram_topics=false if you would rather the config said so.",
        )
    return ProbeCheck(
        "per-experiment topics", False,
        f"chat type {chat_type!r} is not a Topics-enabled forum supergroup, so "
        "notifications.telegram_topics cannot take effect and every experiment "
        "posts to the chat root. Messages still arrive. Enable Topics on the "
        "group (and give the bot Manage Topics), or set telegram_topics=false.",
        advisory=True,
    )
