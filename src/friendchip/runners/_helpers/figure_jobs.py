"""Figures drawn in worker processes: a queue of draw calls, each carrying the
figure context of the thread that asked for it.

A runner that draws many independent figures adds each draw to a `FigureQueue`
where it used to call the draw function, then draws the queue in one dispatch
through `run_jobs_parallel`. The PNG a job writes is the one the driver would
have written: the job runs the same module-level function on a pickled copy of
the same arguments, under the captured `FigureContext` and the driver's
rcParams.
"""

from __future__ import annotations

import contextlib
import logging
import os
import pickle
import sys
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

from friendchip.runners._helpers.parallel import _resolve_backend, run_jobs_parallel
from friendchip.runners._helpers.plotting import (
    applied_figure_context,
    capture_figure_context,
    figure_rc_params,
    over_budget_notes,
    record_over_budget_notes,
)
from friendchip.runners._helpers.scope import ProgressCallback, _section

logger = logging.getLogger(__name__)

#: The admission estimate of one figure worker, passed to `run_jobs_parallel` as
#: ``ram_per_job_bytes``: the interpreter, pandas and matplotlib with one figure
#: open at print resolution. The fixed footprint dominates; a job's rows are small.
FIGURE_JOB_RAM_BYTES = 1024 * 2**20

#: Below this many figures the queue is drawn in the driver: a worker process
#: imports the runner before its first figure (seconds), which a short queue
#: does not earn back at about a third of a second a figure at print resolution.
MIN_FIGURES_FOR_WORKERS = 64

#: One queued draw as it is kept: ``(index, label, payload)``, the payload the
#: pickled ``(draw, args, kwargs, context)``, or that tuple itself when it does
#: not pickle.
_Job = tuple[int, str, Any]


class _Outcome(NamedTuple):
    """What one figure job hands back to the driver."""

    index: int
    error: BaseException | None
    #: Over-budget captions recorded while drawing, in a worker process only.
    notes: tuple[tuple[str, int, str], ...]


def _close_pyplot_figures() -> None:
    """Close what a failed pyplot draw left open, if pyplot is in use here."""
    pyplot = sys.modules.get("matplotlib.pyplot")
    if pyplot is not None:
        with contextlib.suppress(Exception):
            pyplot.close("all")


def _portable(exc: BaseException) -> BaseException:
    """*exc*, or a `RuntimeError` saying the same when it cannot cross a process."""
    try:
        pickle.loads(pickle.dumps(exc))
    except Exception:  # noqa: BLE001 - probe: any failure means "does not pickle"
        return RuntimeError(f"{type(exc).__name__}: {exc}")
    return exc


def _draw_figure_job(
    job: _Job, *, rc: Mapping[str, Any] | None, driver_pid: int
) -> _Outcome:
    """Draw one queued figure under its captured context.

    Module-level, so `run_jobs_parallel` can ship it by reference. A draw that
    raises is returned as the outcome's ``error``, never raised: the driver
    decides, in job order, what a failure means. Idempotent: the figure is
    written atomically to the path its arguments name.
    """
    index, _label, payload = job
    draw, args, kwargs, context = (
        pickle.loads(payload) if isinstance(payload, bytes) else payload
    )
    in_worker = os.getpid() != driver_pid
    before = len(over_budget_notes()) if in_worker else 0
    error: BaseException | None = None
    with applied_figure_context(context, rc):
        try:
            draw(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - boundary: reported per figure
            _close_pyplot_figures()
            error = _portable(exc) if in_worker else exc
    notes = tuple(over_budget_notes()[before:]) if in_worker else ()
    return _Outcome(index, error, notes)


def _label_of(draw: Callable[..., Any], args: tuple, kwargs: Mapping[str, Any]) -> str:
    """A job's name on the dashboard: the file it writes, else the function."""
    for value in (*args, *kwargs.values()):
        if isinstance(value, Path):
            return value.name
    return getattr(draw, "__name__", "figure")


class FigureQueue:
    """Draw calls collected on the driver and drawn in one dispatch.

    `add` where the figure used to be drawn, inside the same `active_scope` /
    `active_exclusions` / `active_footnote` blocks: the context is captured
    there. `draw_all` once every figure of the unit is queued and before
    anything lists the files; then `raise_first_failure`.

    A job pickles the draw function by reference, its arguments and the
    `FigureContext`, at `add`: hand a draw the rows it plots, not the table they
    came from. Later changes to an argument do not reach the figure. A draw that
    does not pickle (a closure, a patched function) is kept as it is, and its
    batch is drawn in the driver.
    """

    def __init__(self) -> None:
        self._jobs: list[_Job] = []
        self._drawn = 0
        self._failures: dict[int, BaseException] = {}

    def __len__(self) -> int:
        return len(self._jobs)

    def add(self, draw: Callable[..., Any], *args: Any, **kwargs: Any) -> int:
        """Queue ``draw(*args, **kwargs)`` under the calling thread's figure
        context; returns the job's index, its place in the drawing order.

        Args:
            draw: A module-level function that draws and saves one figure.
            *args: Its positional arguments; they must pickle.
            **kwargs: Its keyword arguments; they must pickle.
        """
        index = len(self._jobs)
        call = (draw, args, kwargs, capture_figure_context())
        payload: Any
        try:
            payload = pickle.dumps(call, protocol=pickle.HIGHEST_PROTOCOL)
        except (pickle.PicklingError, AttributeError, TypeError):
            payload = call
        self._jobs.append((index, _label_of(draw, args, kwargs), payload))
        return index

    def draw_all(
        self,
        *,
        config: Mapping[str, Any] | None = None,
        progress_callback: ProgressCallback | None = None,
        title: str | None = None,
    ) -> None:
        """Draw every figure queued since the last call.

        Worker processes draw them when there are at least
        `MIN_FIGURES_FOR_WORKERS`; fewer, with a draw that does not pickle, or
        under the ``thread`` backend (a draw may use pyplot and the global random
        state), the driver draws them one by one through the same job function. Outcomes are merged in job order,
        whatever order the workers finished in.

        Args:
            config: The experiment config, for the ``compute`` section's
                ceilings; `None` takes `run_jobs_parallel`'s fallbacks.
            progress_callback: Receives the dispatcher's progress lines.
            title: The live dashboard's heading.
        """
        jobs = self._jobs[self._drawn :]
        self._drawn = len(self._jobs)
        if not jobs:
            return
        backend = _resolve_backend(None, _section(config or {}, "compute"))
        unsent = sum(not isinstance(payload, bytes) for _i, _l, payload in jobs)
        if unsent:
            logger.info(
                "%d of %d figure(s) cannot be sent to a worker process; drawing "
                "them all in the driver",
                unsent,
                len(jobs),
            )
        if unsent or len(jobs) < MIN_FIGURES_FOR_WORKERS or backend == "thread":
            backend = "serial"
        logger.info(
            "Drawing %d figure(s), %.1f MiB of job data, backend=%s",
            len(jobs),
            sum(len(p) for _i, _l, p in jobs if isinstance(p, bytes)) / 2**20,
            backend,
        )
        outcomes, failures = run_jobs_parallel(
            jobs,
            partial(_draw_figure_job, rc=figure_rc_params(), driver_pid=os.getpid()),
            config=config,
            ram_per_job_bytes=FIGURE_JOB_RAM_BYTES,
            backend=backend,
            progress_callback=progress_callback,
            dashboard_title=title or f"{len(jobs)} figure(s)",
            result_failure=_outcome_failure,
        )
        # Job order on both lists (`run_jobs_parallel`), so nothing below
        # depends on which worker finished first.
        for outcome in outcomes:
            record_over_budget_notes(outcome.notes)
            if outcome.error is not None:
                self._failures[outcome.index] = outcome.error
        for job, exc in failures:
            self._failures[job[0]] = exc

    def raise_first_failure(self) -> None:
        """Raise the failure of the first job, in queue order, that wrote no
        figure: what a draw in the driver would have raised there."""
        if self._failures:
            raise self._failures[min(self._failures)]


def _outcome_failure(outcome: _Outcome) -> str | None:
    """The dashboard's line for a job whose draw raised."""
    return None if outcome.error is None else str(outcome.error)
