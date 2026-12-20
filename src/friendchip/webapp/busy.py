"""A marker file that says the webapp is running a stage.

`friendchip configure` can be open for hours without work, or run an export or a
movie render in its own process. From outside, the two look the same. While a stage
runs, the webapp therefore keeps this file, which holds the names of the runs::

    ~/.cache/friendchip/webapp-busy/<host>/<pid>

A reader counts the webapp as busy only while a marker names a live pid, so the marker
of a killed webapp no longer counts. The host keeps apart machines that share a home
directory. The marker is in the home of the user who started the webapp, so it says
nothing to other users.

The path depends only on ``HOME``, because the webapp and the reader run in different
shells. ``FRIENDCHIP_WEBAPP_BUSY_DIR`` replaces it in tests.

Imports only the standard library, as the CLI imports this package.
"""

from __future__ import annotations

import contextlib
import itertools
import logging
import os
import platform
import threading
from collections.abc import Generator
from pathlib import Path

logger = logging.getLogger("friendchip.webapp.busy")

#: Environment variable replacing the marker root (tests only).
BUSY_DIR_ENV = "FRIENDCHIP_WEBAPP_BUSY_DIR"

_lock = threading.Lock()
_active: dict[int, str] = {}
_tokens = itertools.count()


def busy_marker_dir() -> Path:
    """The directory holding this host's webapp busy markers.

    Returns:
        ``<root>/<host>``, where the root is ``FRIENDCHIP_WEBAPP_BUSY_DIR`` when set
        and ``~/.cache/friendchip/webapp-busy`` otherwise, and the host is
        ``platform.node()`` (what ``uname -n`` prints).
    """
    override = os.environ.get(BUSY_DIR_ENV)
    root = (
        Path(override)
        if override
        else Path.home() / ".cache" / "friendchip" / "webapp-busy"
    )
    return root / platform.node()


def _pid_is_dead(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:  # EPERM: alive, someone else's
        return False
    return False


def _sweep_dead(directory: Path) -> None:
    """Remove markers whose webapp died mid-run. Best effort."""
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if name.isdigit() and int(name) != os.getpid() and _pid_is_dead(int(name)):
            with contextlib.suppress(OSError):
                entry.unlink()


def _write_marker(operations: list[str]) -> None:
    directory = busy_marker_dir()
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / str(os.getpid())
    # A non-digit temp name, so a reader never mistakes a half-written file for
    # a marker; os.replace makes the swap atomic.
    tmp = directory / f".{os.getpid()}.tmp"
    tmp.write_text("\n".join(operations) + "\n")
    os.replace(tmp, marker)


def _remove_marker() -> None:
    (busy_marker_dir() / str(os.getpid())).unlink(missing_ok=True)


def _sync_marker(first: bool) -> None:
    """Make the marker match ``_active``. Called with ``_lock`` held; never raises."""
    try:
        if not _active:
            _remove_marker()
            return
        if first:
            _sweep_dead(busy_marker_dir())
        _write_marker(list(_active.values()))
    except (OSError, RuntimeError) as exc:
        # The marker only informs a guard outside this process; the user's run
        # must not fail because a cache directory is unwritable, or because no
        # home directory resolves (``Path.home()`` raises RuntimeError).
        logger.warning("Could not update the webapp busy marker: %s", exc)


@contextlib.contextmanager
def webapp_busy(operation: str) -> Generator[None, None, None]:
    """Mark this process as running ``operation`` for the length of the block.

    Overlapping blocks (two runs in two threads, or nested) share the one marker
    file of this process: it is written when the first block enters, rewritten as
    blocks come and go, and removed when the last one leaves, also when the block
    raises. A failure to write the marker is logged and never reaches the block.

    Args:
        operation: What is running, written into the marker for whoever reads it
            (for example ``"bio2tiff"`` or ``"movies"``).
    """
    with _lock:
        token = next(_tokens)
        first = not _active
        _active[token] = operation
        _sync_marker(first)
    try:
        yield
    finally:
        with _lock:
            _active.pop(token, None)
            _sync_marker(False)
