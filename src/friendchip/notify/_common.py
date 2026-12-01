"""Backend-agnostic pieces of the notification layer.

Everything here is shared by every backend: the HTTP primitives, the three-valued
routing decision, the config readers, and — the part that is easy to get wrong —
the *structured* message. A stage notification is built once as data
(:class:`StageMessage` / :class:`IntroMessage`) and rendered by the backend,
because Telegram speaks HTML and Discord speaks Markdown. Building the string in
the shared layer would force one vendor's markup on the other, which is how a
`<b>` ends up printed literally in a Discord channel.
"""

from __future__ import annotations

import contextlib
import enum
import io
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from friendchip import __version__
from friendchip.config.adapters import experiment_identity_directory, source_dir_path

log = logging.getLogger(__name__)


class _TopicRouting(enum.Enum):
    """Where a stage notification should land when per-experiment threads are on.

    ``TOPIC``   — a thread id resolved; post into the per-experiment thread.
    ``GENERAL`` — post into the channel/chat root. Used both when threads are
                  *off* and when they are *impossible* here (a definitive vendor
                  rejection: the chat is not a forum, the bot can't manage topics,
                  the Discord webhook points at a plain text channel — HTTP 4xx or
                  an ``ok:false`` create response).
    ``SKIP``    — threads are requested and the channel *could* support them, but
                  the id could not be resolved due to a *transient* failure
                  (create timed out, a network blip, an HTTP 5xx, a rate limit
                  that outlived its retries). Drop this one message rather than
                  misfiling it into the root — the pre-create caches the thread,
                  so the next stage resolves it. This is what stops stage messages
                  from appearing in *both* the thread and the root across a run.

    Three values, not two, and the SKIP state is load-bearing: collapsing it is
    the bug this code was already fixed for once.
    """

    TOPIC = "topic"
    GENERAL = "general"
    SKIP = "skip"


# ---------------------------------------------------------------------------
# Structured messages (rendered per backend)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StageMessage:
    """A completed stage, as data. Rendered to markup by the backend."""

    header: str
    status: str
    body: str = ""
    params: list[tuple[str, str]] = field(default_factory=list)
    paths: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class IntroMessage:
    """The one-time per-experiment thread intro, as data.

    ``fields`` is ``(label, value, code)`` — ``code`` asks the backend to render
    the value monospaced (a path, a filename), which is the only formatting
    distinction the intro needs.
    """

    title: str
    fields: list[tuple[str, str, bool]] = field(default_factory=list)
    timestamp: str = ""


# ---------------------------------------------------------------------------
# HTTP primitives
# ---------------------------------------------------------------------------


#: Sent on EVERY request this package makes: Cloudflare 403s a
#: default library User-Agent before Discord's API sees the call, and a mock cannot
#: see that. Lives on the shared primitives so a new backend gets it for free;
#: `_discord` overrides it because Discord requires the ``DiscordBot (url, version)`` FORM.
USER_AGENT = f"FriendChip/{__version__} (+https://github.com/cxen/FriendChip)"


def _env_name(notif: Mapping[str, Any], key: str, default: str) -> str:
    """The NAME of the environment variable a credential is read from: the
    config's ``<key>`` when set, else the backend's default. One expression, used
    by each backend's resolver AND its ``missing_credentials_reason``, so the two
    cannot name different variables."""
    return str(notif.get(key) or default).strip()


def _with_default_headers(
    headers: Mapping[str, str] | None = None, **defaults: str
) -> dict[str, str]:
    """Caller headers, with our defaults filled in where absent.

    ``headers`` are the caller's own and always win; ``defaults`` is for a caller
    that wants to add a default of its own alongside the User-Agent (nothing does
    yet — an ``Accept`` would be the obvious first).

    Case-insensitive on the header name, so a caller that spells it ``user-agent``
    is not given a second one — two ``User-Agent`` headers is a request some edges
    reject outright, which would be this bug again in a new shape.
    """
    merged = dict(headers or {})
    present = {k.lower() for k in merged}
    for name, value in {"User-Agent": USER_AGENT, **defaults}.items():
        if name.lower() not in present:
            merged[name] = value
    return merged


#: How much of an error body is kept for diagnosis. `describe_http_error` prints
#: 200 characters; the rest is read only so the socket is drained before close.
_ERROR_BODY_LIMIT = 4096

#: Attribute the captured body is stashed on. An attribute rather than a wrapper
#: exception so every existing `except urllib.error.HTTPError` still matches and
#: `exc.code` still answers.
_CAPTURED_BODY_ATTR = "_friendchip_body"


def _capture_error_body(exc: urllib.error.HTTPError) -> bytes:
    """Read and stash a bounded error body, then hand it back.

    Idempotent: a second call returns what the first captured, which is what lets
    the body survive the ``close()`` below AND a later read at the raise site.
    """
    cached = getattr(exc, _CAPTURED_BODY_ATTR, None)
    if cached is not None:
        return cached
    raw = b""
    try:
        raw = exc.read(_ERROR_BODY_LIMIT) or b""
    except Exception:  # noqa: BLE001 - diagnostic
        raw = b""
    with contextlib.suppress(Exception):
        setattr(exc, _CAPTURED_BODY_ATTR, raw)
    return raw


def captured_error_body(exc: BaseException) -> bytes:
    """The body ``_urlopen`` captured, or a live read if it was never wrapped."""
    cached = getattr(exc, _CAPTURED_BODY_ATTR, None)
    if cached is not None:
        return cached
    if isinstance(exc, urllib.error.HTTPError):
        return _capture_error_body(exc)
    return b""


@contextlib.contextmanager
def _urlopen(req: urllib.request.Request, timeout: int) -> Any:
    """``urlopen``, capturing then closing the response body on an HTTP error.

    On 4xx/5xx ``urlopen`` raises ``HTTPError``, itself a file-like object, so the
    ``with`` never runs and the body leaks as ``ResourceWarning`` noise.
    Closing it fixed the leak and **destroyed the diagnosis**: every later reader,
    ``describe_http_error`` included, got ``ValueError: I/O operation on closed
    file``, swallowed it, and reported an empty body. So the Cloudflare
    ``1010`` branch — the one that distinguishes an edge refusal from the vendor's
    own 403, which is the single hardest notification fault to diagnose — was
    unreachable through the production path, and its test passed only because it
    builds a fresh open ``HTTPError`` and calls the formatter directly.

    Capturing before closing keeps both properties: the socket is released here,
    and the body is still there to read — which is also how Discord's ``_execute``
    reads a 429's ``retry_after`` (``captured_error_body``) since it came through
    here too.
    """
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            yield response
    except urllib.error.HTTPError as exc:
        _capture_error_body(exc)
        exc.close()
        raise


def _post_json(
    url: str, payload: dict[str, Any], *, timeout: int = 5
) -> dict[str, Any]:
    """POST a JSON payload and return the parsed response ({} if unparseable)."""
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=data,
        headers=_with_default_headers({"Content-Type": "application/json"}),
        method="POST",
    )
    with _urlopen(req, timeout) as response:
        raw = response.read()
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _get_json(
    url: str, *, timeout: int = 10, headers: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """GET a JSON document and return it parsed ({} if unparseable)."""
    req = urllib.request.Request(
        url, headers=_with_default_headers(headers), method="GET"
    )
    with _urlopen(req, timeout) as response:
        raw = response.read()
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _multipart_body(
    fields: Mapping[str, str], files: Mapping[str, Path]
) -> tuple[bytes, str]:
    """Build a multipart/form-data body; returns ``(body, content_type)``."""
    boundary = b"----FriendChipBoundary"
    body = io.BytesIO()
    for key, value in fields.items():
        body.write(b"--" + boundary + b"\r\n")
        body.write(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
        body.write(value.encode() + b"\r\n")
    for field_name, file_path in files.items():
        with open(file_path, "rb") as fh:
            file_data = fh.read()
        body.write(b"--" + boundary + b"\r\n")
        body.write(
            f'Content-Disposition: form-data; name="{field_name}"; '
            f'filename="{file_path.name}"\r\n'.encode()
        )
        body.write(b"Content-Type: image/png\r\n\r\n")
        body.write(file_data + b"\r\n")
    body.write(b"--" + boundary + b"--\r\n")
    return body.getvalue(), f"multipart/form-data; boundary={boundary.decode()}"


def _post_multipart(
    url: str, fields: Mapping[str, str], files: Mapping[str, Path], *, timeout: int = 30
) -> None:
    """POST multipart/form-data with text fields and binary file attachments."""
    data, content_type = _multipart_body(fields, files)
    req = urllib.request.Request(
        url, data=data,
        headers=_with_default_headers({"Content-Type": content_type}),
        method="POST",
    )
    with _urlopen(req, timeout) as response:
        response.read()


def _typed_multipart_body(
    fields: Mapping[str, str], files: Mapping[str, Path]
) -> tuple[bytes, str]:
    """``_multipart_body`` with each file's Content-Type read from its suffix.

    Kept apart from ``_multipart_body`` because that one labels every file
    ``image/png`` and Discord shares it; a movie needs ``video/mp4``.
    """
    import mimetypes

    boundary = b"----FriendChipBoundary"
    body = io.BytesIO()
    for key, value in fields.items():
        body.write(b"--" + boundary + b"\r\n")
        body.write(f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
        body.write(value.encode() + b"\r\n")
    for field_name, file_path in files.items():
        mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        body.write(b"--" + boundary + b"\r\n")
        body.write(
            f'Content-Disposition: form-data; name="{field_name}"; '
            f'filename="{file_path.name}"\r\n'.encode()
        )
        body.write(f"Content-Type: {mime}\r\n\r\n".encode())
        body.write(file_path.read_bytes() + b"\r\n")
    body.write(b"--" + boundary + b"--\r\n")
    return body.getvalue(), f"multipart/form-data; boundary={boundary.decode()}"


def _post_multipart_json(
    url: str,
    fields: Mapping[str, str],
    files: Mapping[str, Path],
    *,
    timeout: int = 600,
) -> dict[str, Any]:
    """POST multipart/form-data and return the parsed JSON answer ({} if none).

    For the movie sender, which needs what ``_post_multipart`` throws away: the
    message ids Telegram assigns. The timeout is long because one request carries
    up to 48 MB.
    """
    data, content_type = _typed_multipart_body(fields, files)
    req = urllib.request.Request(
        url, data=data,
        headers=_with_default_headers({"Content-Type": content_type}),
        method="POST",
    )
    with _urlopen(req, timeout) as response:
        raw = response.read()
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


# ---------------------------------------------------------------------------
# Live probes — what a mock structurally cannot see
# A mock verifies the payload BUILT, never what the edge ACCEPTS (WAF 403s, required
# headers, multipart framing, rate-limit shape). Not a unit test; run via `notify test`.


@dataclass(frozen=True)
class ProbeCheck:
    """One live assertion and what the endpoint actually answered.

    ``advisory`` marks a finding that is worth SAYING but is not a fault: a chat
    that is not a forum means per-experiment topics silently become chat-root
    posts, which the send path treats as a legitimate routing outcome. Reporting
    that as a failure would make ``notify test`` exit 1 on a setup that works
    exactly as its owner intended — and a check that cries wolf is how the real
    one gets waved away.
    """

    name: str
    ok: bool
    detail: str = ""
    advisory: bool = False


@dataclass(frozen=True)
class LiveProbe:
    """A backend's live verdict. ``skipped`` means it was never attempted."""

    backend: str
    checks: list[ProbeCheck] = field(default_factory=list)
    skipped: str = ""

    @property
    def ok(self) -> bool:
        # Counted per check, never "no failures found": a probe that never ran
        # has no failures either, and calling that a pass is the status-record
        # lie this repo keeps banning.
        return bool(self.checks) and all(c.ok or c.advisory for c in self.checks)

    @property
    def failures(self) -> list[ProbeCheck]:
        return [c for c in self.checks if not c.ok and not c.advisory]


def chunk_on_lines(text: str, limit: int) -> list[str]:
    """Split *text* into chunks of at most *limit* characters, on line breaks.

    Both chat backends cap a message and reject an over-long one with a 400
    rather than truncating it, so a stage that lists many output paths would send
    NOTHING at all. The limits differ (Discord 2000, Telegram 4096/1024) and the
    markup differs, but the split is the same operation, so it lives here — it
    was Discord-private while Telegram had no bound at all.

    Splitting on line breaks keeps a bullet intact. A single line longer than the
    limit is hard-split, because there is nowhere better to cut; a caller whose
    markup cannot survive an arbitrary cut repairs the seam itself (see
    ``_telegram._chunk_html``).
    """
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for raw_line in text.split("\n"):
        line = raw_line
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def describe_http_error(exc: BaseException) -> str:
    """A one-line, actionable description of a failed request.

    Names the two cases that look alike and are not: an edge/WAF refusal, which
    arrives before the API and usually means the REQUEST is malformed for the
    network rather than for the vendor, and the vendor's own 4xx.
    """
    if isinstance(exc, urllib.error.HTTPError):
        # `captured_error_body` prefers what `_urlopen` stashed before closing the
        # response; a live read is the fallback for an error raised elsewhere.
        raw = captured_error_body(exc)
        body = raw.decode("utf-8", "replace")[:200].replace("\n", " ").strip()
        with contextlib.suppress(Exception):
            exc.close()
        hint = ""
        if exc.code == 403 and "1010" in body:
            hint = (
                " — this is Cloudflare, not the API: the request was refused at the "
                "edge for its User-Agent before the vendor saw it"
            )
        elif exc.code in (401, 403):
            hint = " — credentials refused, or the edge refused the client"
        elif exc.code == 404:
            hint = " — the URL/endpoint does not exist (a revoked webhook looks like this)"
        elif exc.code == 429:
            hint = " — rate limited"
        return f"HTTP {exc.code}{hint}{(': ' + body) if body else ''}"
    if isinstance(exc, urllib.error.URLError):
        return f"could not reach the host: {exc.reason}"
    return f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# Config readers
# ---------------------------------------------------------------------------


def _notif_section(config: Mapping[str, Any]) -> Mapping[str, Any]:
    notif = config.get("notifications")
    return notif if isinstance(notif, Mapping) else {}


def _resolve_source_dir(config: Mapping[str, Any]) -> Path | None:
    """Where this run's notification sidecars live: the run's OWN directory.

    Delegates to the one resolver. The local copy asked ``experiment`` before
    ``paths``, and a staged working config keeps ``experiment.source_directory``
    at the origin, so every lock, topic and thread cache landed on the share
    while the run wrote to the working dir.
    """
    return source_dir_path(config)


def _experiment_topic_name(config: Mapping[str, Any]) -> str:
    """Name the per-experiment thread after the source microscopy file.

    e.g. ``20260528_TA204+DgenB-R_Glu_Cm0-20.nd2`` →
    ``20260528_TA204+DgenB-R_Glu_Cm0-20``. Capped at 128 chars, which is
    Telegram's forum-topic limit and comfortably inside Discord's 100-char
    thread-name limit once the backend trims further.
    """
    bio = config.get("bio2tiff")
    ref = str(bio.get("reference_file") or "").strip() if isinstance(bio, Mapping) else ""
    name = Path(ref).stem if ref else ""
    if not name:
        exp = config.get("experiment")
        name = str(exp.get("name") or "").strip() if isinstance(exp, Mapping) else ""
    if not name:
        # Third fallback, behind the bio2tiff reference-file stem and
        # experiment.name — the ORIGIN's name while staged, because a scratch
        # directory's name says nothing about which experiment this is.
        identity = experiment_identity_directory(config)
        if identity:
            name = Path(identity).name
    return (name or "FriendChip")[:128]


# ---------------------------------------------------------------------------
# Message construction (backend-agnostic)
# ---------------------------------------------------------------------------


def _build_stage_message(config: Mapping[str, Any], result: Any) -> StageMessage:
    """Turn a :class:`StageResult` into the structured stage notification."""
    status = "✅ Succeeded" if result.return_code == 0 else "❌ Failed"
    experiment_name = ""
    exp = config.get("experiment")
    if isinstance(exp, Mapping):
        experiment_name = str(exp.get("name") or "").strip()

    header = f"FriendChip — {result.stage}"
    if experiment_name:
        header += f" — {experiment_name}"

    details = result.details if isinstance(result.details, Mapping) else {}
    params = [
        (str(label), str(value))
        for label, value in (details.get("notify_params") or [])
    ]
    paths = [
        (str(label), str(path_str))
        for label, path_str in (details.get("notify_paths") or [])
    ]
    return StageMessage(
        header=header,
        status=status,
        body=str(result.message or ""),
        params=params,
        paths=paths,
    )


def _build_intro_message(config: Mapping[str, Any]) -> IntroMessage:
    """Build the one-time thread-intro message (source, scope, timestamp)."""
    from friendchip.config.store import utc_now_iso

    source_dir = _resolve_source_dir(config)
    bio = config.get("bio2tiff")
    bio = bio if isinstance(bio, Mapping) else {}
    exp = config.get("experiment")
    exp = exp if isinstance(exp, Mapping) else {}

    ref = str(bio.get("reference_file") or "").strip()
    name = str(exp.get("name") or "").strip()

    fields: list[tuple[str, str, bool]] = []
    if name:
        fields.append(("Name", name, False))
    if ref:
        fields.append(("Source file", ref, True))
    if source_dir is not None:
        fields.append(("Directory", str(source_dir), True))

    def _selected(section: str) -> list[str]:
        block = config.get(section)
        sel = block.get("selected") if isinstance(block, Mapping) else None
        return [str(v) for v in sel] if isinstance(sel, list) else []

    positions = _selected("positions")
    channels = _selected("channels")
    if positions:
        shown = ", ".join(positions[:10]) + (" …" if len(positions) > 10 else "")
        fields.append((f"Positions ({len(positions)})", shown, False))
    if channels:
        fields.append(("Channels", ", ".join(channels), False))

    frame_range = bio.get("selected_frame_range")
    frame_count = bio.get("detected_frame_count")
    if isinstance(frame_range, (list, tuple)) and len(frame_range) == 2:
        fields.append(("Frames", f"{frame_range[0]}–{frame_range[1]}", False))
    elif isinstance(frame_count, int):
        fields.append(("Frames", f"1–{frame_count}", False))

    # The title carries no emoji: each backend prefixes its own, so the same
    # structured message renders idiomatically in either vendor's markup.
    return IntroMessage(title="New experiment", fields=fields, timestamp=utc_now_iso())


def _dedupe_existing(plot_paths: list[Path] | None) -> list[Path]:
    """Order-preserving dedupe of existing plot files, keyed by resolved path.

    A stage must never send the same figure twice — a runner that lists a plot
    under two path spellings, globs a directory already in its list, or appends
    the same filename in a per-channel loop would otherwise emit duplicates.
    """
    seen: set[Path] = set()
    valid: list[Path] = []
    for p in plot_paths or []:
        if not p.exists():
            continue
        key = p.resolve()
        if key in seen:
            continue
        seen.add(key)
        valid.append(p)
    return valid
