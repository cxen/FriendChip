"""Say when a newer FriendChip release exists.

It asks GitHub at most once a day per user for the latest release of
:data:`RELEASES_REPO`, and keeps the answer in
``~/.cache/friendchip/update_check.json``.

- **It never gets in the way.** The request has a :data:`CHECK_TIMEOUT_S` timeout, and
  runs in the background where a user waits. A failure is a debug log line, and is
  remembered for :data:`CACHE_TTL_S` too.
- **Only the version is sent**, as ``User-Agent: FriendChip/<version>``.
- **Off** under ``FRIENDCHIP_NO_UPDATE_CHECK=1``, ``DO_NOT_TRACK=1`` and in a SLURM job
  (:func:`disabled_reason`).
- **Only a higher version is offered.** An answer older than this install, and
  not given to it, is asked again.
- **The release text is shown as plain text**, and links are built from
  :data:`RELEASES_REPO`.

The webapp, ``friendchip status`` and ``friendchip --version`` show the notice. No
stage, batch run or machine-readable output does.

Imports only the standard library.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from friendchip import __version__
from friendchip.io.install import checkout_root, is_read_only, owner_name

logger = logging.getLogger("friendchip.update_check")

#: The repository whose releases are checked.
RELEASES_REPO = "cxen/FriendChip"
#: The one request this module makes.
LATEST_RELEASE_API = f"https://api.github.com/repos/{RELEASES_REPO}/releases/latest"
#: Where "How to update" points: the wiki's Updating section.
UPDATE_GUIDE_URL = f"https://github.com/{RELEASES_REPO}/wiki/Getting-Started#updating"
#: The command that updates a git install; the notice names it.
UPDATE_COMMAND = "friendchip self-update"
#: The only header sent.
USER_AGENT = f"FriendChip/{__version__}"

#: Seconds the request may take before the check gives up, silently.
CHECK_TIMEOUT_S = 2.0
#: Seconds a recorded answer (or a failed attempt) is reused before asking again.
CACHE_TTL_S = 86400
#: The most of a response read; a larger one is not a release and is ignored.
MAX_RESPONSE_BYTES = 2_000_000
#: The most Highlights bullets a notice shows.
MAX_HIGHLIGHTS = 8
#: The most characters of Highlights a notice shows, all bullets together.
MAX_HIGHLIGHTS_CHARS = 2000
#: Lines of the release body shown when it has no Highlights block.
FALLBACK_LINES = 3

#: Set to ``1`` to turn the check off for this install.
OPT_OUT_ENV = "FRIENDCHIP_NO_UPDATE_CHECK"
#: The cross-tool convention, honoured the same way.
DO_NOT_TRACK_ENV = "DO_NOT_TRACK"

_HIGHLIGHTS_HEADING = re.compile(r"^\s*###\s+Highlights\s*$", re.IGNORECASE)
_HEADING = re.compile(r"^\s*#{1,6}\s")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")

_cache_lock = threading.Lock()
_thread_lock = threading.Lock()
_background: threading.Thread | None = None


@dataclass(frozen=True)
class ReleaseInfo:
    """One published release, as the notice shows it.

    ``url`` is the release's page, built from :data:`RELEASES_REPO` and the
    version, never read from the response.
    """

    version: str
    url: str
    published_at: str
    highlights: tuple[str, ...]

    @property
    def changelog_url(self) -> str:
        """The whole CHANGELOG at this release's tag."""
        return f"https://github.com/{RELEASES_REPO}/blob/v{self.version}/CHANGELOG.md"


def _release(
    version: str, published_at: str, highlights: tuple[str, ...]
) -> ReleaseInfo:
    return ReleaseInfo(
        version=version,
        url=f"https://github.com/{RELEASES_REPO}/releases/tag/v{version}",
        published_at=published_at,
        highlights=highlights,
    )


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() not in ("", "0", "false", "no", "off")


def disabled_reason() -> str | None:
    """Why the check is off here, or ``None`` when it may run.

    Off under ``FRIENDCHIP_NO_UPDATE_CHECK`` or ``DO_NOT_TRACK`` set to anything
    but empty, ``0``, ``false``, ``no`` or ``off``, and inside a SLURM
    allocation. The one gate: nothing reads or writes the cache, starts a thread
    or makes a request while it says no.
    """
    for name in (OPT_OUT_ENV, DO_NOT_TRACK_ENV):
        if _truthy(os.environ.get(name)):
            return f"{name} is set"
    from friendchip.runners._helpers import _under_slurm

    if _under_slurm():
        return "running inside a SLURM allocation"
    return None


def cache_path() -> Path:
    """The per-user cache: ``~/.cache/friendchip/update_check.json``.

    It reads ``HOME`` and nothing else, as the webapp's busy markers do, so every
    shell a user opens finds the same file.
    """
    return Path.home() / ".cache" / "friendchip" / "update_check.json"


def _version(text: str) -> str | None:
    """``text`` as a canonical version (``v`` prefix dropped), or ``None``."""
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError:
        return None
    try:
        return str(Version(text.strip().removeprefix("v")))
    except InvalidVersion:
        return None


def is_newer(latest: str, installed: str) -> bool:
    """Whether ``latest`` is a later version than ``installed``.

    A version either side cannot be read as (or ``packaging`` cannot be
    imported) is never newer: the notice stays silent rather than guess.

    Args:
        latest: The release's version, e.g. ``0.21.0``.
        installed: The running FriendChip's version.
    """
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError:
        return False
    try:
        return Version(latest) > Version(installed)
    except InvalidVersion:
        return False


def _plain(text: str) -> str:
    """Markdown emphasis, code ticks and link targets dropped: the notice shows text."""
    text = _LINK.sub(r"\1", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    return " ".join(text.split())


def parse_highlights(body: str) -> tuple[str, ...]:
    """The short what's-new of a release body, as plain-text lines.

    The body's ``### Highlights`` block up to the next heading, one entry per
    bullet (a wrapped bullet's continuation lines joined to it). A body without
    that block gives its first :data:`FALLBACK_LINES` lines of text instead; the
    notice always links the full changelog beside them. At most
    :data:`MAX_HIGHLIGHTS` entries and :data:`MAX_HIGHLIGHTS_CHARS` characters.

    Args:
        body: The release's Markdown body, as GitHub returns it.
    """
    lines = body.replace("\r\n", "\n").split("\n")
    start = next(
        (i for i, line in enumerate(lines) if _HIGHLIGHTS_HEADING.match(line)), None
    )
    entries: list[str] = []
    if start is not None:
        for line in lines[start + 1 :]:
            if _HEADING.match(line):
                break
            bullet = _BULLET.match(line)
            if bullet:
                entries.append(bullet.group(1))
            elif line.strip() and entries:
                entries[-1] += " " + line.strip()
    else:
        for line in lines:
            if not line.strip() or _HEADING.match(line):
                continue
            bullet = _BULLET.match(line)
            entries.append(bullet.group(1) if bullet else line)
            if len(entries) == FALLBACK_LINES:
                break
    kept: list[str] = []
    used = 0
    for entry in (_plain(e) for e in entries):
        if not entry:
            continue
        if len(kept) == MAX_HIGHLIGHTS or used + len(entry) > MAX_HIGHLIGHTS_CHARS:
            break
        kept.append(entry)
        used += len(entry)
    return tuple(kept)


def _release_from_payload(payload: Any) -> ReleaseInfo | None:
    """The release GitHub described, or ``None`` when the payload is not one."""
    if not isinstance(payload, dict):
        return None
    if payload.get("draft") or payload.get("prerelease"):
        return None
    tag = payload.get("tag_name")
    version = _version(tag) if isinstance(tag, str) else None
    if version is None:
        return None
    body = payload.get("body")
    published = payload.get("published_at")
    return _release(
        version,
        published if isinstance(published, str) else "",
        parse_highlights(body) if isinstance(body, str) else (),
    )


#: The opener; a test replaces it, so no test ever reaches the network.
_urlopen = urllib.request.urlopen


def _fetch() -> ReleaseInfo | None:
    """Ask GitHub once. ``None``, with a debug line, on any failure."""
    request = urllib.request.Request(
        LATEST_RELEASE_API, headers={"User-Agent": USER_AGENT}
    )
    try:
        with _urlopen(request, timeout=CHECK_TIMEOUT_S) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        # URLError and HTTPError (the 404 of a private repository, a 403 rate
        # limit) are OSError, and so is a timeout.
        logger.debug("update check: no answer from %s (%s)", LATEST_RELEASE_API, exc)
        return None
    if len(raw) > MAX_RESPONSE_BYTES:
        logger.debug(
            "update check: response over %d bytes, ignored", MAX_RESPONSE_BYTES
        )
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        logger.debug("update check: the response is not JSON (%s)", exc)
        return None
    release = _release_from_payload(payload)
    if release is None:
        logger.debug("update check: the response names no published release")
    return release


def _read_cache() -> dict[str, Any]:
    try:
        data = json.loads(cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError):  # RuntimeError: no home directory
        return {}
    return data if isinstance(data, dict) else {}


def _write_cache(changes: dict[str, Any]) -> None:
    """Merge ``changes`` into the cache file, atomically; a failure is a debug line."""
    from friendchip.config.store import save_text_atomic

    with _cache_lock:
        data = {**_read_cache(), **changes}
        try:
            save_text_atomic(
                cache_path(), json.dumps(data, indent=2, sort_keys=True) + "\n"
            )
        except (OSError, RuntimeError) as exc:  # RuntimeError: no home directory
            logger.debug("update check: cache not written (%s)", exc)


def _given_to(entry: dict[str, Any]) -> list[str]:
    """The installs a kept answer was given to, in the order they asked.

    ``given_to`` lists them; ``installed`` names the last one, and is all an
    older FriendChip sharing the home writes, so it counts too.
    """
    given = entry.get("given_to")
    names = [v for v in given if isinstance(v, str)] if isinstance(given, list) else []
    last = entry.get("installed")
    if isinstance(last, str) and last not in names:
        names.append(last)
    return names


def _outdated(entry: dict[str, Any], version: str) -> bool:
    """Whether a kept answer naming ``version`` is older than this install and
    was not given to it: an answer from before the install was updated."""
    return is_newer(__version__, version) and __version__ not in _given_to(entry)


def _cached_release(cache: dict[str, Any]) -> ReleaseInfo | None:
    """The kept answer, or ``None`` when there is none or it is `_outdated`."""
    entry = cache.get("release")
    if not isinstance(entry, dict):
        return None
    version = entry.get("version")
    version = _version(version) if isinstance(version, str) else None
    if version is None or _outdated(entry, version):
        return None
    highlights = entry.get("highlights")
    published = entry.get("published_at")
    return _release(
        version,
        published if isinstance(published, str) else "",
        tuple(h for h in highlights if isinstance(h, str))
        if isinstance(highlights, list)
        else (),
    )


def _is_fresh(cache: dict[str, Any], now: float) -> bool:
    checked = cache.get("checked_at")
    if isinstance(checked, bool) or not isinstance(checked, (int, float)):
        return False
    return 0 <= now - checked < CACHE_TTL_S


def _second_ask_failed(cache: dict[str, Any]) -> bool:
    """Whether the last request was the second ask for an `_outdated` answer, and
    failed. The record counts only for the request it was written with, so an
    answer written since, by any install, is judged anew."""
    failed = cache.get("second_ask_failed_at")
    return failed is not None and failed == cache.get("checked_at")


def latest_release() -> ReleaseInfo | None:
    """The latest published release, from the cache, or asked of GitHub when
    the cache is older than :data:`CACHE_TTL_S`.

    A kept answer older than this install and not given to it is asked again
    within the day (`_outdated`); the same answer given again adds this install
    to the ones it was given to. A failed request keeps the release the
    cache already held, for every install it still holds for, and records the
    attempt, so it is not repeated within the day. ``None`` while the check is
    off (:func:`disabled_reason`) or when no release is known. Never raises.
    """
    if disabled_reason() is not None:
        return None
    cache = _read_cache()
    kept = _cached_release(cache)
    # A kept entry that gives no release: outdated (or unreadable).
    unusable = kept is None and isinstance(cache.get("release"), dict)
    if _is_fresh(cache, time.time()) and (not unusable or _second_ask_failed(cache)):
        return kept
    release = _fetch()
    now = time.time()
    changes: dict[str, Any] = {"checked_at": now}
    if release is not None:
        # The installs this answer was given to (`_outdated`): the same answer
        # given again adds this install, so installs of different versions each
        # ask once, never each other's ask over again.
        # Read again: another process may have asked while this one did, and its
        # install would drop out of the list.
        entry = _read_cache().get("release")
        given = (
            _given_to(entry)
            if isinstance(entry, dict)
            and isinstance(entry.get("version"), str)
            and _version(entry["version"]) == release.version
            else []
        )
        if __version__ not in given:
            given.append(__version__)
        changes["release"] = {
            "version": release.version,
            "published_at": release.published_at,
            "highlights": list(release.highlights),
            "given_to": given,
            # The last install it was given to, all an older FriendChip reads.
            "installed": __version__,
        }
    elif unusable:
        # The entry stays: an older install sharing this home may still read it.
        changes["second_ask_failed_at"] = now
    _write_cache(changes)
    return release if release is not None else kept


def latest_release_waiting(wait_s: float = CHECK_TIMEOUT_S) -> ReleaseInfo | None:
    """:func:`latest_release`, waited on for at most ``wait_s`` seconds.

    For a command whose user asked (``friendchip --version``): the request runs
    in a daemon thread, so a name lookup that hangs past the request's own
    timeout still costs no more than ``wait_s``; past it, the cache's answer.

    Args:
        wait_s: The most seconds to wait for a fresh answer.
    """
    if disabled_reason() is not None:
        return None
    answer: list[ReleaseInfo | None] = []

    def _ask() -> None:
        try:
            answer.append(latest_release())
        except Exception:  # an update check never takes anything down
            logger.debug("update check failed", exc_info=True)

    thread = threading.Thread(target=_ask, name="friendchip-update-check", daemon=True)
    thread.start()
    thread.join(wait_s)
    return answer[0] if answer else _cached_release(_read_cache())


def notice_line(release: ReleaseInfo) -> str:
    """The one line a command prints when ``release`` is newer than this install.

    Args:
        release: The newer release (:func:`available_update`).
    """
    root = checkout_root()
    how = (
        f"this install belongs to the account {owner_name(root)}, which updates it "
        "for everyone"
        if is_read_only(root)
        else f"run `{UPDATE_COMMAND}`"
    )
    return (
        f"FriendChip {release.version} is available (you have {__version__}). "
        f"Full changelog: {release.changelog_url}  How to update: {how} "
        f"({UPDATE_GUIDE_URL})"
    )


def _check_quietly() -> None:
    try:
        latest_release()
    except Exception:  # an update check never takes anything down
        logger.debug("update check failed", exc_info=True)


def start_background_check() -> threading.Thread | None:
    """Refresh the cache from a daemon thread, so nothing waits for it.

    Returns the thread, or ``None`` when the check is off or one is already
    running.
    """
    global _background
    if disabled_reason() is not None:
        return None
    with _thread_lock:
        if _background is not None and _background.is_alive():
            return None
        _background = threading.Thread(
            target=_check_quietly, name="friendchip-update-check", daemon=True
        )
        _background.start()
        return _background


def available_update() -> ReleaseInfo | None:
    """The cached release when it is newer than the installed FriendChip.

    Reads the cache only; ``None`` while the check is off, when nothing is
    cached, or when the installed version is as new.
    """
    if disabled_reason() is not None:
        return None
    release = _cached_release(_read_cache())
    if release is None or not is_newer(release.version, __version__):
        return None
    return release


def dismiss(version: str) -> bool:
    """Hide the notice for ``version``; a later release shows it again.

    Stored in the same per-user cache. Returns whether it was recorded: never
    while the check is off, nor for a string that is not a version.

    Args:
        version: The release version the user dismissed, e.g. ``0.21.0``.
    """
    canonical = _version(version)
    if disabled_reason() is not None or canonical is None:
        return False
    _write_cache({"dismissed": canonical})
    return True


def notice_payload() -> dict[str, Any]:
    """What the webapp's update notice reads (``GET /api/update``).

    ``enabled`` (false while :func:`disabled_reason` says no, then nothing else
    is filled in), ``installed``, ``checking`` (a background check is still
    running, so ask again shortly), ``dismissed`` (the user hid this version) and
    ``update``: ``None``, or the newer release's ``version``, ``published_at``,
    ``highlights``, ``changelog_url``, ``release_url`` and ``guide_url``.
    """
    reason = disabled_reason()
    payload: dict[str, Any] = {
        "enabled": reason is None,
        "installed": __version__,
        "checking": False,
        "dismissed": False,
        "update": None,
    }
    if reason is not None:
        return payload
    background = _background
    payload["checking"] = background is not None and background.is_alive()
    release = available_update()
    if release is None:
        return payload
    payload["dismissed"] = _read_cache().get("dismissed") == release.version
    payload["update"] = {
        "version": release.version,
        "published_at": release.published_at,
        "highlights": list(release.highlights),
        "changelog_url": release.changelog_url,
        "release_url": release.url,
        "guide_url": UPDATE_GUIDE_URL,
    }
    return payload
