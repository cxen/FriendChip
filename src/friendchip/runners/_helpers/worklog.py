"""Worker-side log records reach the stage's own log file.

A spawned worker inherits no logging handler, so a stage log would hold only the
driver's lines. Each worker writes its own ``worker-<pid>.log`` in a driver-made
temp dir (never a shared append), and the driver drains it into the stage log
between job completions, so a killed run keeps everything drained so far. The
worker also mirrors records to stderr at ``driver_console_level`` (env override
``FRIENDCHIP_WORKER_CONSOLE_LEVEL``), no propagation. Inert without a stage log.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import sys
import tempfile
import time
import weakref

from .scope import logger

# The logger every FriendChip module is a child of; the stage FileHandler that
# `ui.console.open_file_log` attaches lives here, and so does the worker's copy.
_ROOT_NAME = "friendchip"

# Matches the stage log's own line shape (ui/console.open_file_log) so a drained
# worker line reads like a driver line, plus the pid — without it a blank-mask
# error cannot be attributed to a position once the worker has exited.
_WORKER_FORMAT = "%(asctime)s %(name)s %(levelname)s [worker %(process)d] %(message)s"
_WORKER_DATEFMT = "%Y-%m-%dT%H:%M:%SZ"


def _stage_log_handlers() -> list[logging.FileHandler]:
    """The driver's open stage-log handlers, if any."""
    root = logging.getLogger(_ROOT_NAME)
    return [h for h in root.handlers if isinstance(h, logging.FileHandler)]


def driver_console_level() -> int | None:
    """The level the DRIVER's console is showing, for the worker to mirror.

    Read on the driver and shipped to the worker, so "does this line reach a
    terminal?" is answered by one rule for driver and worker records alike, in
    every environment. ``None`` means "no console replica" — the user asked for
    silence.

    ``FRIENDCHIP_WORKER_CONSOLE_LEVEL`` overrides it: a level name, or ``off``.
    This is the volume knob that the file half of this module made affordable —
    the stage log holds every record either way, so quietening the console now
    loses nothing.
    """
    override = os.environ.get("FRIENDCHIP_WORKER_CONSOLE_LEVEL", "").strip().lower()
    if override:
        if override in ("off", "none", "silent"):
            return None
        # `getLevelNamesMapping`, not `getLevelName(str)`: the string form of the
        # latter is the documented-mistake path ty 0.0.80 flags; the mapping is
        # the name -> level table it was reading anyway.
        named = logging.getLevelNamesMapping().get(override.upper())
        if named is not None:
            return named
        logger.warning(
            "[worklog] ignoring FRIENDCHIP_WORKER_CONSOLE_LEVEL=%r (not a level name)",
            override,
        )
    console = [
        h
        for h in logging.getLogger(_ROOT_NAME).handlers
        if not isinstance(h, logging.FileHandler)
    ]
    if not console:
        # The driver shows nothing of its own, so the worker shows what
        # `logging.lastResort` used to print for it and no more: WARNING.
        return logging.WARNING
    # A handler left at NOTSET (0) handles everything its logger passes; the
    # driver's own floor is then the logger level, so read that rather than
    # reporting "level 0" as a mirror-able number.
    return min(h.level for h in console) or logging.WARNING


def _owns_a_console_handler(log: logging.Logger) -> bool:
    """Does this logger already write to a stream ITSELF?

    Only true in a worker that inherited the driver's handlers — a ``fork``ed
    pool, which [INV-15] forbids for the GPU path but a future backend could
    reach. Installing a second replica there would double every line.
    """
    return any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
        for h in log.handlers
    )


# Worker-process state. A worker runs many jobs in sequence, so the handlers are
# installed once and reused; the dir is the identity, so a second dispatch with a
# fresh temp dir re-installs rather than writing into the previous run's file.
_INSTALLED_DIR: str | None = None


def _install_worker_handlers(dir_path: str, console_level: int | None) -> None:
    """Give this worker process handlers for the stage log and the console.

    Idempotent per directory, and never raises: a job must not fail because its
    logging could not be set up.
    """
    global _INSTALLED_DIR
    if dir_path == _INSTALLED_DIR:
        return
    root = logging.getLogger(_ROOT_NAME)
    fmt = logging.Formatter(_WORKER_FORMAT, datefmt=_WORKER_DATEFMT)
    fmt.converter = time.gmtime  # type: ignore[assignment]
    # Do not also hand our records to the *python root* logger, whose handler in
    # the omnipose env is cellpose's `basicConfig`. The driver refuses for the
    # same reason (ui.console.setup_logging), and it is what lets the replica
    # below be installed unconditionally rather than only where nothing else
    # prints — the ancestor handler is now unreachable, so it cannot double.
    root.propagate = False
    if console_level is not None and not _owns_a_console_handler(root):
        replica = logging.StreamHandler(sys.stderr)
        replica.setLevel(console_level)
        replica.setFormatter(fmt)
        root.addHandler(replica)
    try:
        path = os.path.join(dir_path, f"worker-{os.getpid()}.log")
        handler: logging.Handler = logging.FileHandler(path, encoding="utf-8")
    except OSError:  # a vanished temp dir is not a reason to fail the job
        logger.debug("[worklog] could not open a worker log in %s", dir_path)
        return
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(fmt)
    root.addHandler(handler)
    # A logger drops a record below its own level before reaching any handler, and
    # a worker's `friendchip` logger is NOTSET → it inherits the python root's
    # WARNING. DEBUG matches what the stage log captures on the driver (see
    # open_file_log, which lowers it for exactly this reason); the console replica
    # carries its own level, so this does not make the terminal noisier.
    root.setLevel(logging.DEBUG)
    _INSTALLED_DIR = dir_path


def worker_output_sink(dir_path: str) -> None:
    """Point THIS process's stdout/stderr file descriptors at its own worker log file.

    Called at worker start, only while the driver paints a live region. C extensions
    and libraries write straight at fd 1/2, and a foreign write shifts rich's ``Live``
    redraw, leaving orphaned panel frames (exit-time noise is harmless). Output goes to ``worker-<pid>.log`` for the relay. Never raises.

    """
    try:
        path = os.path.join(dir_path, f"worker-{os.getpid()}.log")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    except OSError:
        return
    try:
        for stream in (sys.stdout, sys.stderr):
            with contextlib.suppress(Exception):
                stream.flush()
        os.dup2(fd, 1)
        os.dup2(fd, 2)
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)


def worker_log_call(job, *, _fn, _dir: str, _driver_pid: int, _console: int | None):
    """Install this worker's log handlers, then run ``_fn(job)``.

    The logging analogue of ``_pinned_call`` / ``_reporting_call``, and applied
    outermost so anything they emit is captured too. Module-level so the partial
    that binds it stays picklable for the spawn / cloudpickle path.

    ``_driver_pid`` is the guard that keeps these *worker*-only handlers: were the
    wrapped callable ever run in the driver (a future backend, a fallback that
    stops using a pool), a second FileHandler there would double every driver line
    in the stage log, and turning off ``propagate`` would change what the driver
    itself prints.

    Args:
        job: The job, passed through to ``_fn`` unchanged.
        _fn: The job callable the dispatcher wraps.
        _dir: The relay directory; this worker logs to
            ``<_dir>/worker-<pid>.log``, which the driver drains into the stage
            log.
        _driver_pid: The driver's PID; when this call runs in that process no
            handler is installed.
        _console: The level of the worker's stderr replica handler (the driver
            console's level); ``None`` installs none, as while a live dashboard
            owns the terminal.
    """
    if os.getpid() != _driver_pid:
        _install_worker_handlers(_dir, _console)
    return _fn(job)


class WorkerLogRelay:
    """Driver side: collect the workers' log files into the stage log.

    Owns its temp directory from the constructor (``weakref.finalize``), not from
    a ``close()`` a raising caller may never reach — the ownership rule
    ``LiveDashboard`` had to learn.
    """

    def __init__(self) -> None:
        self._dir = tempfile.mkdtemp(prefix=f"friendchip-worklog-{os.getpid()}-")
        self._offsets: dict[str, int] = {}
        self._finalizer = weakref.finalize(
            self, shutil.rmtree, self._dir, ignore_errors=True
        )

    @property
    def dir(self) -> str:
        return self._dir

    def drain(self) -> None:
        """Append whatever the workers have written since the last drain.

        Reads bytes, not text: a text-mode ``tell()`` is an opaque cookie, and a
        line still being written must be left for the next drain rather than
        split. Never raises — losing a log line must not fail a stage.
        """
        targets = _stage_log_handlers()
        if not targets:
            return
        try:
            names = sorted(os.listdir(self._dir))
        except OSError:
            return
        for name in names:
            offset = self._offsets.get(name, 0)
            try:
                with open(os.path.join(self._dir, name), "rb") as fh:
                    fh.seek(offset)
                    data = fh.read()
            except OSError:
                continue
            if not data:
                continue
            cut = data.rfind(b"\n")
            if cut == -1:  # no complete line yet — re-read it next time
                continue
            self._offsets[name] = offset + cut + 1
            self._write(data[: cut + 1].decode("utf-8", errors="replace"), targets)

    @staticmethod
    def _write(text: str, targets: list[logging.FileHandler]) -> None:
        for handler in targets:
            handler.acquire()
            try:
                stream = getattr(handler, "stream", None)
                if stream is not None:
                    stream.write(text)
                    stream.flush()
            except (OSError, ValueError):  # closed / full — cosmetic, never fatal
                logger.debug(
                    "[worklog] could not write to the stage log", exc_info=True
                )
            finally:
                handler.release()

    def close(self) -> None:
        """Final drain, then drop the directory."""
        self.drain()
        self._finalizer()


def make_worker_log_relay() -> WorkerLogRelay | None:
    """A relay when the driver has a stage log to relay INTO, else ``None``.

    Gating on the stage log is what keeps this free where it would have no reader:
    a test, a webapp request or an ad-hoc call makes no temp directory and wraps
    no callable, so nothing about those paths changes.
    """
    if not _stage_log_handlers():
        return None
    try:
        return WorkerLogRelay()
    except OSError:
        logger.debug("[worklog] could not create a relay directory", exc_info=True)
        return None
