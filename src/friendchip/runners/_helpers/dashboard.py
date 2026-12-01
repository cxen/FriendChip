"""Live terminal dashboard for ``run_jobs_parallel`` (Applet sync Feature 4).

A rich ``Live`` overlay that shows, during a parallel per-job loop, an overall
progress bar (M/N + elapsed), a compact per-job status list, and a rolling event
tail — driven entirely from the **main-thread** ``on_result`` / progress path
(``run_jobs_parallel`` reports job completion there, never from inside a worker).

Design contract (all enforced here so the caller stays trivial):

* **Purely cosmetic — never affects execution.** Every method swallows its own
  errors; a broken dashboard degrades to the plain log path and the job loop runs
  to completion regardless. The caller wires it and ignores whether it worked.
* **Degrades off a real terminal.** ``make_dashboard`` returns ``None`` unless the
  mode allows it (``FRIENDCHIP_PROGRESS`` / explicit) *and* it is the main process
  *and* (in ``auto``) stdout is a real TTY. Under SLURM batch, an SSH pipe, or a
  nohup/systemd launch it is off and behaviour is unchanged.
* **This is a *terminal* overlay — it never reaches a browser.** The webapp runs
  stages in a daemon *thread* of the Flask process (not a subprocess) and does not
  redirect stdout, so a run started from the browser renders into the shell that
  launched the server, while the browser gets only the SSE log. Two stages started
  concurrently there (movies + bio2tiff) each build a dashboard; rich allows one
  ``Live`` per console, so only the first paints and the second tracks silently,
  which is all its browser bar needs (``active_snapshot(owner)``).
* **Never loses log history.** It renders on the shared ``friendchip.ui.console``
  console, so ``console.log`` lines the runners emit still print *above* the live
  region (rich routes them there) and the file log keeps its full stream.
* **One live display.** The CLI already runs a ``Progress`` spinner around each
  stage; rich allows a single active ``Live`` per console, so the dashboard
  suspends that outer live on enter and restores it on exit.

``on_result`` is completion-granularity, so a job's terminal states are still
pending → done / failed. On top of that, a running job can stream *intra-job*
progress: a worker calls :func:`report_job_progress` and the row grows a live
``k/N`` bar. The transport is one tiny counter file per job in a temp dir —
deliberately not a scheduler-native queue, because a file works identically on all
four backends (native / process / thread / serial) and for the raw-pool runners
(``bio2tiff``) that never touch ``run_jobs_parallel``.
"""
from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import threading
import time
import weakref
from collections import deque
from collections.abc import Generator, Iterable
from typing import Any

from .scope import _resolve_choice

# Status vocabulary: glyph + colour, paired so it reads on a mono terminal /
# for colour-blind users (never colour-only). Colours use the console theme's
# friendchip.* styles so the whole dashboard follows one palette (gruvbox); the
# glyph carries the meaning if the theme is ever stripped.
# Plain theme-name styles (not "bold friendchip.*"): rich resolves a bare theme
# name but not a name combined with an attribute, so "bold friendchip.success"
# would silently render unstyled. friendchip.error already carries bold.
_STATUS: dict[str, tuple[str, str]] = {
    "pending": ("⏳", "friendchip.muted"),
    "done": ("✓", "friendchip.success"),
    "failed": ("✗", "friendchip.error"),
}

_VALID_MODES = frozenset({"auto", "on", "off", "plain"})

# Above this many jobs the per-job list is replaced by a counts line, so a
# 200-position run doesn't render a 200-row table every refresh.
_MAX_LISTED_JOBS = 30


def _resolve_mode(explicit: str | None) -> str:
    """Dashboard mode: explicit arg → ``FRIENDCHIP_PROGRESS`` env → ``auto``.

    Routed through :func:`_resolve_choice` so ``FRIENDCHIP_PROGRESS=of`` is
    reported rather than silently becoming ``auto`` — the user asked for no
    dashboard and got one. This is the cheapest of the four permissive-fallback sites and the only purely cosmetic one: a wrong mode changes nothing but the
    terminal. It warns anyway, because someone who misspelled the variable is not
    getting the silence they asked for either way, and the de-duplicated line is
    what tells them why.
    """
    for candidate in (explicit, os.environ.get("FRIENDCHIP_PROGRESS")):
        # Strip before the truthiness test: a blank value is UNSET, so it must fall
        # through to the next source in silence rather than trip the warning.
        if candidate is not None and str(candidate).strip():
            return _resolve_choice(
                candidate, _VALID_MODES, "auto", setting="FRIENDCHIP_PROGRESS"
            )
    return "auto"


_BAR_WIDTH = 12


def _job_label(job: Any) -> str:
    """A short, human label for a job (row heading), truncated for the table."""
    if isinstance(job, (tuple, list)) and job:
        parts = [str(p) for p in job if isinstance(p, (str, int, float, bool))]
        label = " ".join(parts) if parts else repr(job[0])
    else:
        label = str(job)
    label = label.replace("\n", " ")
    return label if len(label) <= 28 else label[:27] + "…"


# -- intra-job progress channel (worker side) -------------------------------
#
# Thread-local, not a module global: the ``thread`` backend runs several jobs in
# one process, so a global would cross-wire their counters.
_local = threading.local()


def report_job_progress(done: int, total: int) -> None:
    """Report intra-job progress (``done`` of ``total``) from inside a worker.

    A no-op unless the calling thread is inside :func:`job_progress` — so a runner
    calls it unconditionally and pays nothing when no dashboard is active. Never
    raises: the dashboard is cosmetic and must not fail a job.

    Args:
        done: Units of this job finished so far (cast to ``int``).
        total: Units of this job in all (cast to ``int``); the bar is
            ``done`` of ``total``.
    """
    path = getattr(_local, "progress_path", None)
    if not path:
        return
    # Small enough to land in one write; a torn read is handled reader-side.
    with contextlib.suppress(OSError, ValueError), open(path, "w") as fh:
        fh.write(f"{int(done)} {int(total)}")


@contextlib.contextmanager
def job_progress(path: str | None) -> Generator[None, None, None]:
    """Bind this thread's :func:`report_job_progress` calls to one job's counter.

    ``path`` of ``None`` (no dashboard) leaves reporting a no-op.

    Args:
        path: The job's counter file in the dashboard's temp directory, which
            each report overwrites with ``"<done> <total>"``. The thread's
            previous binding is restored on exit.
    """
    prev = getattr(_local, "progress_path", None)
    _local.progress_path = path
    try:
        yield
    finally:
        _local.progress_path = prev


# -- headless consumers (the webapp) ----------------------------------------
# A registered headless consumer makes ``make_dashboard`` build a tracking-only
# dashboard (no rich ``Live``) so ``report_job_progress`` counters flow with no
# terminal (the webapp feeds them to SSE). Off by default: CLI/SLURM runs pay nothing.
_headless_consumers = 0
_active_lock = threading.Lock()
_active: list[LiveDashboard] = []


def enable_headless_progress() -> None:
    """Track job progress even with no terminal, for :func:`active_snapshot`."""
    global _headless_consumers
    _headless_consumers += 1


def active_snapshot(owner: int | None = None) -> dict[str, Any] | None:
    """Progress of the running dispatch, for an out-of-band consumer (the webapp).

    Returns the most recently started active dashboard's :meth:`snapshot`, or
    ``None`` when nothing is running. Safe to call from another thread — the
    webapp's ticker does exactly that while the stage runs in a sibling thread.

    ``owner`` restricts the search to the dashboard entered by that thread
    (``threading.get_ident()`` of the thread running the stage). The webapp must
    pass it: it can run two stages at once (a movies render started during a
    bio2tiff export), and an unscoped "most recent" would feed both browser bars
    from whichever dashboard started last.

    Args:
        owner: The ``threading.get_ident()`` of the thread that entered the
            dashboard; ``None`` takes the most recent active one of any thread.
    """
    with _active_lock:
        candidates = (
            [d for d in _active if d._owner == owner] if owner is not None else _active
        )
        dash = candidates[-1] if candidates else None
    return dash.snapshot() if dash is not None else None


def terminal_overlay_active(owner: int | None = None) -> bool:
    """Is a dashboard currently PAINTING a terminal?

    rich's ``Live`` redraws by cursor arithmetic assuming it owns the screen; a separate
    PROCESS writing to the same terminal shifts it and leaves debris (a thread through
    the same ``Console`` is serialised and is fine). Worker logging setup
    asks this. Tracking-only dashboards (``render=False``, the webapp) return False.

    """
    with _active_lock:
        candidates = (
            [d for d in _active if d._owner == owner] if owner is not None else _active
        )
        return any(d._render_enabled and d._alive for d in candidates)


def make_dashboard(
    jobs: Iterable[Any],
    *,
    title: str,
    mode: str | None = None,
) -> LiveDashboard | None:
    """Return a ``LiveDashboard`` when enabled for this invocation, else ``None``.

    ``None`` means the caller keeps its plain progress path unchanged. Never
    raises — any failure to construct the dashboard degrades to ``None``. The
    returned dashboard renders to the terminal only when one is attached; with a
    headless consumer registered and no TTY it tracks silently.

    Args:
        jobs: The jobs about to be dispatched, one row each, labelled as the
            dispatcher labels them; an empty list gives ``None``.
        title: The dashboard's heading.
        mode: ``"auto"`` (draw only on a real terminal), ``"on"`` (draw even
            without a terminal, unless another dashboard is already painting),
            ``"off"`` / ``"plain"`` (never draw; a headless consumer still
            gets data). ``None`` or blank reads ``FRIENDCHIP_PROGRESS``, else
            ``"auto"``; an unknown value warns and is ``"auto"``.
    """
    resolved = _resolve_mode(mode)
    try:
        import multiprocessing

        if multiprocessing.current_process().name != "MainProcess":
            return None  # only the dispatching main process tracks
        # NESTED in this thread: a runner driving its OWN stage-level dashboard
        # around ``run_jobs_parallel`` (growth_movies) wins; the inner fan-out
        # reports into it via ``job_progress``. Another THREAD's stage (the webapp
        # runs a movies render beside a bio2tiff export) gets its own dashboard —
        # tracking only while another one paints, because rich allows a single
        # ``Live`` per console. A process-wide "one at a time" left that second
        # stage's browser bar without job detail.
        me = threading.get_ident()
        with _active_lock:
            if any(d._owner == me for d in _active):
                return None
            other_painting = any(d._render_enabled for d in _active)
        from friendchip.ui.console import console

        # ``auto`` (default) requires a real terminal; ``on`` forces it (the user
        # opted in, e.g. to a file they will strip — their call). ``off``/``plain``
        # silences the terminal overlay but must NOT silence the webapp's bars —
        # they are different surfaces, so the headless consumer still gets data.
        render = not other_painting and (
            resolved == "on"
            or (resolved == "auto" and bool(getattr(console, "is_terminal", False)))
        )
        if not render and not _headless_consumers:
            return None
        job_list = list(jobs)
        if not job_list:
            return None
        return LiveDashboard(job_list, title=title, console=console, render=render)
    except Exception:  # noqa: BLE001 - besteffort: dashboard is cosmetic
        return None


def _sync_console_width(console: Any) -> None:
    """Make the console agree with the terminal it is actually writing to.

    **rich prefers the `COLUMNS` environment variable over asking the terminal**,
    so a stale value — inherited from a wider shell, or a pane resized after the
    process started — makes every line render wider than the pane. The pane then
    WRAPS each line to two or three physical lines while rich, on the next
    refresh, moves the cursor up by the *logical* line count. The arithmetic is
    off by the wrap factor, so each frame leaves the tail of the previous one
    behind: orphaned panel borders, a title and a top border sharing one line,
    and the same body redrawn under itself.

    Reproduced 2026-08-24 by rendering at `COLUMNS=200` into an 80-column pty —
    identical debris; the matched-width control is clean.

    `os.get_terminal_size(fd)` is a raw ioctl and is the ground truth for what
    will physically wrap, unlike `shutil.get_terminal_size`, which consults
    `COLUMNS` first and would inherit the same lie. Silent no-op when stdout is
    not a terminal (a pipe, a log file, CI).
    """
    import os
    import sys

    try:
        stream = getattr(sys, "__stdout__", None)
        if stream is None or not stream.isatty():
            return
        real = os.get_terminal_size(stream.fileno()).columns
    except (OSError, ValueError, AttributeError):
        return
    if real > 0 and getattr(console, "width", real) != real:
        console.width = real



def _topmost_live(console: Any) -> Any:
    """The console's currently-active rich ``Live``, or None.

    rich 14 held one ``_live``; rich 15 replaced it with a ``_live_stack`` and made
    ``set_live`` stack instead of raising ``LiveError``, so reading only the old name
    returned None and both displays painted the terminal at once. Both spellings are
    read; the maintainers' test suite asserts one exists.

    """
    stack = getattr(console, "_live_stack", None)
    if stack:
        return stack[-1]
    return getattr(console, "_live", None)


class LiveDashboard:
    """Job-progress tracking, plus an optional rich ``Live`` terminal overlay.

    Construct via :func:`make_dashboard`. Use as a context manager around the
    dispatch loop; call :meth:`on_result` / :meth:`on_error` / :meth:`log` from
    the (main-thread) result callbacks. Every public method is defensive: a
    rendering error is swallowed and the dashboard goes quiet rather than
    propagating into the job loop.

    ``render=False`` keeps all the tracking (statuses + intra-job counters, read
    via :meth:`snapshot`) but draws nothing — that is how the webapp gets numbers
    for the browser without a terminal.
    """

    def __init__(
        self, jobs: list[Any], *, title: str, console: Any, render: bool = True
    ) -> None:
        from rich.progress import (
            BarColumn,
            MofNCompleteColumn,
            Progress,
            SpinnerColumn,
            TaskProgressColumn,
            TextColumn,
            TimeElapsedColumn,
        )

        self._console = console
        # Push the shared gruvbox palette so this dashboard's semantic style
        # names (friendchip.*, bar.*, progress.*) resolve even when handed a
        # console that wasn't built with the theme (tests, ad-hoc callers). A
        # no-op-ish stack push on the production console, which already has it.
        with contextlib.suppress(Exception):
            from friendchip.ui.console import FRIENDCHIP_THEME

            console.push_theme(FRIENDCHIP_THEME)
        self._render_enabled = render
        self._title = title
        self._labels = [_job_label(j) for j in jobs]
        self._total = len(self._labels)
        self._status: list[str] = ["pending"] * self._total
        self._n_done = 0
        self._n_failed = 0
        self._events: deque[tuple[str, str]] = deque(maxlen=6)
        self._start = time.monotonic()
        # Intra-job counters: one file per distinct label, polled by _render.
        self._dir = tempfile.mkdtemp(prefix="friendchip-progress-")
        # The CREATOR owns the directory, not `__exit__`. A dashboard that is built
        # and never entered — a runner that raises before its `with`, or a test that
        # only inspects the object — otherwise strands it, and `/tmp` here is a
        # 31 GiB tmpfs, i.e. RAM. Measured 2026-08-09: 271 stray counter dirs.
        # `__exit__` still removes it eagerly; this only catches what it cannot.
        self._finalizer = weakref.finalize(
            self, shutil.rmtree, self._dir, ignore_errors=True
        )
        self._paths: dict[str, str] = {}
        for i, lbl in enumerate(self._labels):
            self._paths.setdefault(lbl, os.path.join(self._dir, str(i)))
        self._counters: list[tuple[int, int]] = [(0, 0)] * self._total
        self._counters_at = 0.0
        self._live: Any = None
        self._prev_live: Any = None
        self._alive = False
        # Thread that entered this dashboard, i.e. the one running the stage.
        # active_snapshot() uses it to tell two concurrent stages apart.
        self._owner: int | None = None
        # No explicit column styles: BarColumn/TaskProgressColumn/TimeElapsedColumn
        # default to the theme names (bar.*, progress.percentage, progress.elapsed),
        # so the console theme (gruvbox) colours space/bar/percentage/time centrally.
        self._progress = Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TaskProgressColumn(),
            TimeElapsedColumn(),
            console=console,
            auto_refresh=False,
        )
        self._task = self._progress.add_task(title, total=self._total or None)

    # -- context management -------------------------------------------------

    def __enter__(self) -> LiveDashboard:
        self._owner = threading.get_ident()
        with _active_lock:
            _active.append(self)
        if not self._render_enabled:
            return self  # tracking-only (webapp): never touch the console
        try:
            from rich.live import Live

            # Before anything is drawn: a console that thinks it is wider than
            # the pane leaves debris on every refresh (see `_sync_console_width`).
            _sync_console_width(self._console)
            # Suspend the CLI's outer Progress before starting ours.
            self._prev_live = _topmost_live(self._console)
            if self._prev_live is not None:
                try:
                    self._prev_live.stop()
                except Exception:  # noqa: BLE001 - besteffort
                    self._prev_live = None
            # ``get_renderable`` (not a baked Group): Live calls it on every 8 Hz
            # tick, so _render re-reads the intra-job counters and a running job's
            # bar advances with no main-thread event to trigger it.
            self._live = Live(
                get_renderable=self._render,
                console=self._console,
                refresh_per_second=8,
                transient=False,
                vertical_overflow="crop",
            )
            self._live.start(refresh=True)
            self._alive = True
        except Exception:  # noqa: BLE001 - besteffort: fall back to plain path
            self._teardown_partial()
        return self

    def __exit__(self, *_exc: Any) -> None:
        with _active_lock, contextlib.suppress(ValueError):
            _active.remove(self)
        if not self._render_enabled:
            shutil.rmtree(self._dir, ignore_errors=True)
            return
        if self._alive:
            with contextlib.suppress(Exception):
                self._refresh()  # final frame with the terminal state
        with contextlib.suppress(Exception):
            if self._live is not None:
                self._live.stop()
        # Restore the CLI's outer Progress live so the spinner resumes.
        with contextlib.suppress(Exception):
            if self._prev_live is not None:
                self._prev_live.start(refresh=True)
        self._alive = False
        shutil.rmtree(self._dir, ignore_errors=True)
        # A compact final line survives in scrollback after the overlay clears.
        self._print_summary()

    def _teardown_partial(self) -> None:
        with contextlib.suppress(Exception):
            if self._live is not None:
                self._live.stop()
        with contextlib.suppress(Exception):
            if self._prev_live is not None:
                self._prev_live.start(refresh=True)
        self._live = None
        self._alive = False

    # -- event hooks (main thread) -----------------------------------------

    def on_result(self, job: Any, _res: Any = None) -> None:
        self._mark(job, "done")

    def on_error(self, job: Any, exc: Any = None) -> None:
        self._mark(job, "failed")
        if exc is not None:
            self._events.append(
                ("friendchip.error", f"✗ {_job_label(job)}: {exc}")
            )
        self._refresh()

    def log(self, message: str) -> None:
        """Record a rolling event line (also visible in the footer tail)."""
        style = "friendchip.muted"
        low = message.lower()
        if any(k in low for k in ("error", "failed", "exception")):
            style = "friendchip.error"
        elif any(k in low for k in ("warn", "skip")):
            style = "friendchip.warning"
        elif any(k in low for k in ("done", "complete", "finish", "ok", "verified")):
            style = "friendchip.success"
        self._events.append((style, message))
        self._refresh()

    def will_render(self) -> bool:
        """Will this dashboard paint a terminal once entered?

        Distinct from :func:`terminal_overlay_active`, which asks whether one IS
        painting *now*. A caller that must decide before ``__enter__`` — as
        ``run_jobs_parallel`` does, since it constructs the dashboard well before
        the ``with`` — has to ask this instead, or it reads False and turns off
        the very protections it is setting up.
        """
        return bool(self._render_enabled)

    def snapshot(self) -> dict[str, Any]:
        """Current progress as plain JSON-able data (for the webapp's SSE feed).

        ``percent`` counts a running job's own ``k/N`` as a fraction of one job, so
        the bar advances *within* a position instead of stepping once per position.
        """
        self._read_counters()
        partial_frac = 0.0
        jobs: list[dict[str, Any]] = []
        for i, lbl in enumerate(self._labels):
            done, total = self._counters[i]
            status = self._status[i]
            if status == "pending" and total > 0:
                partial_frac += max(0.0, min(1.0, done / total))
            jobs.append(
                {"label": lbl, "status": status, "done": done, "total": total}
            )
        finished = self._n_done + self._n_failed
        percent = (
            round(100.0 * min(self._total, finished + partial_frac) / self._total, 1)
            if self._total
            else 0.0
        )
        return {
            "title": self._title,
            "total": self._total,
            "done": self._n_done,
            "failed": self._n_failed,
            "percent": percent,
            "jobs": jobs,
        }

    def progress_paths(self) -> dict[str, str]:
        """``{job label: counter file}`` — hand to a worker via :func:`job_progress`.

        Keyed by ``_job_label`` (the dashboard's identity notion everywhere), so
        two jobs with the same label share a row *and* a counter — a cosmetic
        collision, same as ``_mark``'s.
        """
        return dict(self._paths)

    # -- internals ----------------------------------------------------------

    def _read_counters(self) -> None:
        """Poll the per-job counter files (throttled; called from the render path)."""
        now = time.monotonic()
        if now - self._counters_at < 0.2:
            return
        self._counters_at = now
        for i, lbl in enumerate(self._labels):
            if self._status[i] != "pending":
                continue
            try:
                with open(self._paths[lbl]) as fh:
                    done, total = fh.read().split()
                self._counters[i] = (int(done), int(total))
            except (OSError, ValueError, KeyError):
                pass  # not started yet, or a torn write — keep the last value

    def _mark(self, job: Any, status: str) -> None:
        try:
            label = _job_label(job)
            for i, lbl in enumerate(self._labels):
                if lbl == label and self._status[i] == "pending":
                    self._status[i] = status
                    break
            if status == "done":
                self._n_done += 1
            elif status == "failed":
                self._n_failed += 1
            with contextlib.suppress(Exception):
                self._progress.update(self._task, completed=self._n_done + self._n_failed)
            self._refresh()
        except Exception:  # noqa: BLE001 - besteffort
            pass

    def _refresh(self) -> None:
        if not self._alive or self._live is None:
            return
        with contextlib.suppress(Exception):
            # refresh(), not update(): the Live holds a _LiveRenderable and
            # replacing it with a baked Group would freeze the intra-job bars.
            self._live.refresh()

    def _render(self) -> Any:
        from rich.console import Group
        from rich.panel import Panel
        from rich.progress_bar import ProgressBar
        from rich.table import Table
        from rich.text import Text

        elapsed = time.monotonic() - self._start
        header = Panel(
            Text(self._title, style="friendchip.stage"),
            subtitle=f"{self._n_done} done · {self._n_failed} failed · "
            f"{elapsed:5.1f}s",
            border_style="friendchip.info",
            padding=(0, 1),
        )

        body: Any
        self._read_counters()
        # Which rows to draw. Under the cap, all of them. Over it, only the jobs
        # actually in flight — a live counter is the one "this job has started"
        # signal we have, and in-flight count is bounded by concurrency (4-12),
        # not by total. Previously anything over the cap dropped the table
        # entirely, so every wide stage (tracking 60, data_quality 40, lineage
        # 180, growth_movies 174) showed one static line while logs scrolled past.
        if self._total <= _MAX_LISTED_JOBS:
            indices = list(range(len(self._labels)))
        else:
            indices = [
                i
                for i, st in enumerate(self._status)
                if st == "pending" and self._counters[i][1] > 0
            ][:_MAX_LISTED_JOBS]
        table = Table(box=None, show_header=False, padding=(0, 1, 0, 0))
        table.add_column("badge", justify="left", no_wrap=True)
        table.add_column("job", justify="left", overflow="ellipsis")
        table.add_column("bar", justify="left", no_wrap=True)
        table.add_column("count", justify="right", no_wrap=True)
        for i in indices:
            lbl, st = self._labels[i], self._status[i]
            glyph, style = _STATUS.get(st, ("·", "friendchip.muted"))
            done, total = self._counters[i]
            # A real ProgressBar (same construct as the main bar) so the
            # per-job row matches it: themed fill/track, sub-cell resolution,
            # not the old fixed-width unicode string. Count + percentage in
            # their own theme colours (progress.download / progress.percentage).
            if st == "pending" and total > 0:
                bar: Any = ProgressBar(total=total, completed=done, width=_BAR_WIDTH)
                count = Text.assemble(
                    (f"{done}/{total} ", "progress.download"),
                    (f"{round(100 * done / total):3d}%", "progress.percentage"),
                )
            else:
                bar = Text("")
                count = Text("")
            table.add_row(Text(f"{glyph} {st}", style=style), Text(lbl), bar, count)

        # Always carry the totals when rows are elided, so a wide stage (or one
        # whose workers report no per-job progress, leaving nothing in flight to
        # draw) still shows where it is.
        if len(indices) < self._total:
            n_pending = self._total - self._n_done - self._n_failed
            counts = Text(
                f"⏳ {n_pending} pending   ✓ {self._n_done} done   "
                f"✗ {self._n_failed} failed   (of {self._total})",
                style="friendchip.muted",
            )
            body = Group(table, counts) if indices else counts
        else:
            body = table
        # Framed like the header and the events tail: the job rows are the part a
        # reader actually watches, and a bare table between two panels read as a
        # gap in the overlay rather than as its middle.
        body = Panel(
            body,
            title="jobs",
            title_align="left",
            border_style="friendchip.muted",
            padding=(0, 1),
        )

        footer_lines = [Text(msg, style=style) for style, msg in self._events]
        footer = Panel(
            Group(*footer_lines) if footer_lines else Text("", style="friendchip.muted"),
            title="events",
            title_align="left",
            border_style="friendchip.muted",
            padding=(0, 1),
        )
        return Group(header, self._progress, body, footer)

    def _print_summary(self) -> None:
        try:
            elapsed = time.monotonic() - self._start
            style = "friendchip.error" if self._n_failed else "friendchip.success"
            self._console.print(
                f"{self._title}: {self._n_done} ok / {self._n_failed} failed "
                f"in {elapsed:.1f}s",
                style=style,
            )
        except Exception:  # noqa: BLE001 - besteffort
            pass
