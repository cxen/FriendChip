"""Full-quality Telegram movies over MTProto, for a movie past the Bot API's limit.

The HTTP Bot API takes uploads of up to 50 MB, so ``friendchip notify send``
shrinks a larger movie (``_telegram_albums``). MTProto, Telegram's own protocol,
takes up to 2 GB from a bot. This module is that route, through Telethon, and it
is used for a movie over ``UPLOAD_LIMIT_BYTES`` only when ALL of these hold:

- Telethon and cryptg import (declared in the ``bioio`` env; imported lazily,
  here only, so ``friendchip.notify`` never pulls them in);
- the user has set an api_id and api_hash (env vars named by
  ``notifications.telegram_api_id_env`` / ``telegram_api_hash_env``, like the
  bot token's; from https://my.telegram.org, one pair per USER, never shipped,
  never written to a config, never logged);
- the session file, in the user's config directory (never an experiment
  directory), is the user's own and mode 600.

Without the env vars the route is silently absent and the sender shrinks as
before; with them but without the packages (an env installed before they were
declared) the sender says so once per pass. A route that is configured but cannot be used, or an upload
that fails, says so in one line naming the exception TYPE only, and the movie
goes the Bot API way (shrunk, else its path) in the same pass. Nothing is posted
twice: the MTProto route EDITS the album placeholder (``edit_message`` with
``file=``), and a fallback edits the same placeholder.

Telethon logs in AS THE BOT (the bot token, never a phone number), and the
session file is reused across runs so a login does not hit Telegram's flood
limits. One client per sender pass, under a per-user lock on the session (it is
an SQLite file; two senders, one per experiment, would otherwise collide).

**MTProto does not read ``HTTPS_PROXY``**: it connects straight to Telegram's
data centres over TCP. A node that reaches ``api.telegram.org`` only through a
proxy reaches nothing here; the first connect fails within
``CONNECT_TIMEOUT_S`` and the rest of the pass uses the Bot API.

Async (Telethon is asyncio-only) is confined to this module, inside the sender
process, each call under a time limit.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import importlib.util
import logging
import os
import stat
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ._common import _env_name, _notif_section, _resolve_source_dir

log = logging.getLogger(__name__)

DEFAULT_API_ID_ENV = "FRIENDCHIP_TELEGRAM_API_ID"
DEFAULT_API_HASH_ENV = "FRIENDCHIP_TELEGRAM_API_HASH"

#: What a bot may upload over MTProto: 2 GB. Past it the Bot API route (a shrunk
#: copy, else the path) is the only one.
MTPROTO_LIMIT_BYTES = 2000 * 1024 * 1024
#: Connecting and logging in. A node that cannot reach Telegram's data centres
#: (a proxy-only network) fails within this, once per pass.
CONNECT_TIMEOUT_S = 60.0
#: One upload's limit: this floor plus the file at ``UPLOAD_MIN_RATE_BPS``
#: (a 154 MB movie: about 12 minutes).
UPLOAD_FLOOR_S = 120.0
UPLOAD_MIN_RATE_BPS = 256 * 1024
#: How long a sender waits for another sender's MTProto session before using
#: the Bot API for this pass.
SESSION_LOCK_WAIT_S = 600.0
#: How often a long upload (or a wait for the session) marks the experiment's
#: sender lock as alive (``outbox.SENDER_LOCK_STALE_S`` is 900 s).
KEEPALIVE_EVERY_S = 30.0

_PROXY_VARS = ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy")


def user_config_dir() -> Path:
    """FriendChip's per-user directory: ``$XDG_CONFIG_HOME/friendchip``, else
    ``~/.config/friendchip``. Holds what belongs to a person, not an experiment."""
    base = os.environ.get("XDG_CONFIG_HOME", "").strip()
    root = Path(base) if base else Path.home() / ".config"
    return root / "friendchip"


def session_path(token: str) -> Path:
    """The MTProto session file for this bot, in the user's config directory.

    Named by the bot's id (the token's part before the colon, which is public),
    so a second bot gets its own login. A token without that shape is named by
    a hash, never by any part of the secret.
    """
    head = token.split(":", 1)[0]
    name = head if head.isdigit() else hashlib.sha256(token.encode()).hexdigest()[:16]
    return user_config_dir() / "telegram" / f"bot{name}.session"


def packages_present() -> bool:
    """Telethon and cryptg can be imported (without importing either)."""
    return all(importlib.util.find_spec(m) is not None for m in ("telethon", "cryptg"))


def api_credentials(notif: Mapping[str, Any]) -> tuple[int, str] | None | str:
    """The user's ``(api_id, api_hash)``; None when either is unset; a reason
    when they are set but unusable. The values are never put in the reason."""
    id_env = _env_name(notif, "telegram_api_id_env", DEFAULT_API_ID_ENV)
    hash_env = _env_name(notif, "telegram_api_hash_env", DEFAULT_API_HASH_ENV)
    raw_id = os.environ.get(id_env, "").strip()
    api_hash = os.environ.get(hash_env, "").strip()
    if not raw_id or not api_hash:
        return None
    if not raw_id.isdigit():
        return f"${id_env} is not a number"
    return int(raw_id), api_hash


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def prepare_session_file(path: Path, config: Mapping[str, Any]) -> str:
    """Create the session file mode 600 in a mode-700 directory; "" when usable.

    Created BEFORE Telethon opens it, because SQLite would create it under the
    umask (usually world-readable), and it holds the bot's login. An existing
    file that others can read, or that is not the user's, is refused rather than
    fixed: it may already have been read.

    Args:
        path: ``session_path(token)``.
        config: The experiment config: the session must not be inside it.
    """
    source = _resolve_source_dir(config)
    if source is not None and _is_within(path, source):
        return f"the session file {path} is inside the experiment directory"
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path.parent, 0o700)
        if not path.exists():
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        st = path.stat()
    except OSError as exc:
        return f"the session file {path} could not be prepared ({type(exc).__name__})"
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        return f"the session file {path} belongs to another user"
    if stat.S_IMODE(st.st_mode) & 0o077:
        return f"the session file {path} is readable by others; chmod 600 it"
    return ""


# Module attributes, so a test replaces them without Telethon or a movie.
def make_client(session: Path, api_id: int, api_hash: str) -> Any:
    """A Telethon client on *session*; called inside the uploader's event loop."""
    from telethon import TelegramClient

    # receive_updates=False: a sender that never reads updates must not take
    # them from the bot's other consumers.
    return TelegramClient(
        str(session), api_id, api_hash,
        receive_updates=False, connection_retries=2, request_retries=2,
        flood_sleep_threshold=60,
    )


def video_attributes(movie: Path) -> list[Any]:
    """The video's own duration and size, which Telethon cannot read without
    ``hachoir`` (it would declare a 1x1, 0 s video)."""
    from telethon.tl.types import DocumentAttributeVideo

    from friendchip.runners._helpers import video_geometry

    geom = video_geometry(movie)
    if geom is None:
        return []
    duration, w, h = geom
    return [DocumentAttributeVideo(duration=duration, w=w, h=h, supports_streaming=True)]


def _entity(chat_id: str) -> int | str:
    """The chat as Telethon wants it: a ``-100…`` id as an int (a string would be
    read as a username), a ``@name`` as it is."""
    text = chat_id.strip()
    return int(text) if text.lstrip("-").isdigit() else text


def upload_timeout(size_bytes: int) -> float:
    """The time limit for one upload of *size_bytes*."""
    return UPLOAD_FLOOR_S + size_bytes / UPLOAD_MIN_RATE_BPS


class MtprotoUploader:
    """One sender pass's MTProto client: connected on first use, closed by ``close``.

    ``place_movie`` answers True when the placeholder now holds the full movie
    and False when the caller should take the Bot API route. After the first
    failure the uploader is off for the rest of the pass, so a network that
    cannot reach Telegram costs one ``CONNECT_TIMEOUT_S``, not one per movie.
    """

    def __init__(
        self,
        *,
        token: str,
        api_id: int,
        api_hash: str,
        session: Path,
        chat_id: str,
        keepalive: Callable[[], None],
        say: Callable[[str], None],
    ) -> None:
        self._token = token
        self._api_id = api_id
        self._api_hash = api_hash
        self._session = session
        self._chat = _entity(chat_id)
        self._keepalive = keepalive
        self._say = say
        self._loop: asyncio.AbstractEventLoop | None = None
        self._client: Any = None
        self._opened: Any = None
        self._lock_fd: int | None = None
        self._off = ""
        self._last_alive = 0.0
        self.placed = 0

    @property
    def off(self) -> str:
        """Why the route is off for the rest of the pass; "" while it is on."""
        return self._off

    def _alive(self) -> None:
        now = time.monotonic()
        if now - self._last_alive >= KEEPALIVE_EVERY_S:
            self._last_alive = now
            self._keepalive()

    def _turn_off(self, why: str) -> None:
        self._off = why
        self._say(f"  MTProto: {why}; large movies go through the Bot API for the rest of this pass")
        self._disconnect()

    def _run(self, coro: Any, timeout: float) -> Any:
        assert self._loop is not None
        return self._loop.run_until_complete(asyncio.wait_for(coro, timeout))

    def _take_session_lock(self) -> bool:
        try:
            import fcntl
        except ImportError:  # not a POSIX box: one sender at a time is the user's job
            return True
        lock_path = self._session.with_suffix(".lock")
        fd = os.open(str(lock_path), os.O_CREAT | os.O_WRONLY, 0o600)
        deadline = time.monotonic() + SESSION_LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    return False
                self._alive()
                time.sleep(2.0)
                continue
            self._lock_fd = fd
            return True

    def _connect(self) -> bool:
        if self._client is not None:
            return True
        try:
            if not self._take_session_lock():
                self._turn_off("another sender is using the MTProto session")
                return False
        except OSError as exc:
            self._turn_off(f"the session lock could not be taken ({type(exc).__name__})")
            return False
        if any(os.environ.get(v) for v in _PROXY_VARS):
            self._say("  MTProto connects to Telegram directly; HTTPS_PROXY is not used for it")
        self._loop = asyncio.new_event_loop()

        async def _login() -> Any:
            client = make_client(self._session, self._api_id, self._api_hash)
            self._opened = client  # disconnected even if the login times out
            await client.connect()
            if not await client.is_user_authorized():
                await client.sign_in(bot_token=self._token)
            return client

        try:
            self._client = self._run(_login(), CONNECT_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - boundary: any failure falls back to the Bot API
            self._turn_off(f"connecting failed ({type(exc).__name__})")
            return False
        self._keep_private()
        return True

    def _keep_private(self) -> None:
        # SQLite owns the file once open; keep it 600 whatever it did.
        with contextlib.suppress(OSError):
            os.chmod(self._session, 0o600)

    def place_movie(
        self, message_id: int, movie: Path, caption_html: str, thumb: Path | None
    ) -> bool:
        """Put *movie*, full size, in place of the placeholder *message_id*.

        Args:
            message_id: The album placeholder to edit.
            movie: The movie on disk (at most ``MTPROTO_LIMIT_BYTES``).
            caption_html: The caption it carries once in place (Telegram HTML).
            thumb: A small JPEG for the video's thumbnail, or None.
        """
        if self._off or not self._connect():
            return False
        client = self._client
        size = movie.stat().st_size

        def _progress(_sent: int, _total: int) -> None:
            self._alive()

        async def _place() -> None:
            handle = await client.upload_file(
                str(movie), file_name=movie.name, progress_callback=_progress
            )
            await client.edit_message(
                self._chat, message_id, text=caption_html, parse_mode="html",
                file=handle, attributes=video_attributes(movie), thumb=thumb and str(thumb),
                supports_streaming=True,
            )

        try:
            self._run(_place(), upload_timeout(size))
        except Exception as exc:  # noqa: BLE001 - boundary: any failure falls back to the Bot API
            if type(exc).__name__ == "MessageNotModifiedError":
                # The placeholder already holds this movie: an earlier edit landed.
                self.placed += 1
                return True
            self._turn_off(f"uploading {movie.name} failed ({type(exc).__name__})")
            return False
        self.placed += 1
        return True

    def _disconnect(self) -> None:
        client, self._client, self._opened = self._client or self._opened, None, None
        loop, self._loop = self._loop, None
        if loop is not None:
            if client is not None:
                with contextlib.suppress(Exception):
                    loop.run_until_complete(asyncio.wait_for(client.disconnect(), 15))
            with contextlib.suppress(Exception):
                loop.close()
            self._keep_private()
        if self._lock_fd is not None:
            with contextlib.suppress(OSError):
                os.close(self._lock_fd)  # releases the flock
            self._lock_fd = None

    def close(self) -> None:
        """Disconnect and release the session; safe to call more than once."""
        self._disconnect()


def uploader_for(
    config: Mapping[str, Any],
    token: str,
    chat_id: str,
    *,
    keepalive: Callable[[], None],
    say: Callable[[str], None],
) -> MtprotoUploader | None:
    """The MTProto route for this pass, or None to keep the Bot API's.

    Silent when the api_id/api_hash are unset (the route is optional); one
    ``say`` line when they are set but the route cannot be used, Telethon or
    cryptg missing included (an env installed before they were declared). Nothing connects until the first large movie.

    Args:
        config: The experiment config (the env var names; where the experiment is).
        token: The bot token (MTProto logs in as the bot).
        chat_id: The chat the albums are in.
        keepalive: Marks the experiment's sender lock alive during a long upload.
        say: One line per thing worth telling the user.
    """
    creds = api_credentials(_notif_section(config))
    if creds is None:
        return None
    if not packages_present():
        # The user asked for the route (the pair is set) but this env predates
        # it: say so, or every large movie is shrunk with no word why.
        say("MTProto is configured but not used: Telethon/cryptg are not installed "
            "here (run `pixi install -e bioio` in this checkout)")
        return None
    if isinstance(creds, str):
        say(f"MTProto is configured but not used: {creds}")
        return None
    session = session_path(token)
    problem = prepare_session_file(session, config)
    if problem:
        say(f"MTProto is configured but not used: {problem}")
        return None
    api_id, api_hash = creds
    return MtprotoUploader(
        token=token, api_id=api_id, api_hash=api_hash, session=session,
        chat_id=chat_id, keepalive=keepalive, say=say,
    )
