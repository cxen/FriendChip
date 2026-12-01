"""The parallel execution layer: ``run_jobs_parallel`` and its backend
implementations (native / process / thread / serial), plus CPU-path thread pinning.
The single canonical entry for every per-position/per-job stage loop.

``native`` is the default and the one that matters: spawned worker processes, one
job in flight each, handed out by the driver so a worker death is attributable to
the job that caused it. See the section comment above ``_run_jobs_native``.
``process`` (``ProcessPoolExecutor``) is kept as a second opinion and for the
callers that want the stdlib's semantics; ``thread`` is for genuinely I/O-bound
work; ``serial`` is in-process and is what tests pin when they need to patch."""
from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, nullcontext
from functools import partial
from typing import Any

from friendchip.config.store import LEGACY_SCALAR_VALUES

from .allocation import (
    _effective_cpu_count,
)
from .compute import (
    THREAD_ENV_VARS,
    _auto_ram_jobs,
    _cap_worker_cpu_threads,
    _compute_number,
    _finite_or,
    _host_available_bytes,
    _ram_admission,
)
from .dashboard import (
    _job_label,
    job_progress,
    make_dashboard,
    terminal_overlay_active,
)
from .scope import (
    ProgressCallback,
    _emit,
    _n_workers,
    _resolve_choice,
    _section,
    logger,
)
from .worklog import (
    WorkerLogRelay,
    driver_console_level,
    make_worker_log_relay,
    worker_log_call,
    worker_output_sink,
)

_VALID_BACKENDS = {"native", "thread", "process", "serial"}

#: What an unrecognised, empty or absent backend resolves to. Named rather than
#: restated so the docstring, the fallback and the warning cannot disagree.
_DEFAULT_BACKEND = "native"

# Spellings that once named a real backend and no longer do. Resolving one to the
# default is a COMPLETED MIGRATION, not a mistake, so it must stay silent — which is
# what makes the distinction below load-bearing rather than decorative. Derived from
# `config/store.py`'s LEGACY_SCALAR_VALUES rather than restated, so the set that is
# forgiven here and the set that gets rewritten on the next config migration cannot
# drift apart.
_LEGACY_BACKENDS = frozenset(LEGACY_SCALAR_VALUES[("compute", "backend")])


# Legacy ceiling for a call site that names no cap AND does not opt into
# RAM-adaptive sizing. Deliberately NOT applied to a RAM-sized stage — see the
# comment at its use in run_jobs_parallel.
_DEFAULT_CAP = 4







def _resolve_backend(explicit: str | None, compute: Mapping[str, Any]) -> str:
    """Backend precedence: explicit arg -> env -> ``compute.backend`` -> the default.

    Blank or absent falls through silently; a legacy spelling (``_LEGACY_BACKENDS``,
    ``"ray"``) resolves to the default silently as a completed migration; anything else
    WARNS and runs the default. The three must stay distinct: blurring them is a
    known bug class.

    """
    for candidate in (
        explicit,
        os.environ.get("FRIENDCHIP_PARALLEL_BACKEND"),
        compute.get("backend"),
    ):
        # Strip BEFORE the truthiness test: `""` already fell through to the next
        # source, but `"  "` did not, so without this a blank-looking config value
        # would trip the warning. A mute value is unset, not wrong.
        if candidate is not None and str(candidate).strip():
            return _resolve_choice(
                candidate,
                _VALID_BACKENDS,
                _DEFAULT_BACKEND,
                setting="compute.backend",
                legacy=_LEGACY_BACKENDS,
            )
    return _DEFAULT_BACKEND


def _in_job_order(indexed: list[tuple[int, Any]]) -> list:
    """Strip the job index off ``(idx, value)`` pairs, in ascending index order.

    **Results are returned in JOB order, not completion order**, and that is part
    of the contract rather than a convenience. Three analysis stages did not
    reproduce themselves run to run — measured 2026-09-19 on a co-culture
    experiment of 2026-09-10, twice from the same commit on the same inputs:
    ``interaction_model`` 27 of 30 output files differed, ``single_cell_analysis`` 34 of
    87, ``growth_significance`` 27 of 198. None of
    them seeds anything and ``interaction_model`` has no RNG at all; the
    differences started in the last one or two significant digits
    (``0.2626833020212536`` → ``…37``), which is a float reduction summing in
    whichever order the workers happened to finish. Each of the three then
    ``pd.concat``s these results and fits a nonlinear model to the concatenation,
    which amplifies that into a different local optimum
    (``starveddrug/mCherry`` Cm 0: ℓ_s 37.307 → 0.500 between two identical runs).

    Fixing it here rather than in the three runners is the one-door form: every
    caller's reduction becomes order-stable at once, and a fourth runner cannot
    acquire the defect by writing a perfectly ordinary ``concat``. It costs one
    sort of a list the driver already holds.

    ``failures`` is ordered the same way, so the log names failed jobs in job
    order too.
    """
    return [value for _idx, value in sorted(indexed, key=lambda pair: pair[0])]


def _run_jobs_serial(
    jobs: list,
    fn: Callable[[Any], Any],
    *,
    accumulate_results: bool = True,
    on_result: Callable[[Any, Any], None] | None,
    progress_callback: ProgressCallback | None,
) -> tuple[list, list]:
    results: list = []
    failures: list = []
    for job in jobs:
        try:
            res = fn(job)
            if accumulate_results:
                results.append(res)
            if on_result is not None:
                on_result(job, res)
        except Exception as exc:  # noqa: BLE001 — recorded, siblings continue
            failures.append((job, exc))
            _emit(progress_callback, f"[parallel] job {job!r} failed: {exc}")
    return results, failures

# --------------------------------------------------------------------------- #
# ``native`` backend ([INV-25]): one job per worker on its own queue, so a death
# names its job and its exit code names the cause (-9 = OOM killer). An exited
# worker's result may still be in flight (``_EXIT_GRACE_S``); the parent watch is a THREAD so it fires mid-job.

#: How long an exited worker's result may still be in flight on the queue.
_EXIT_GRACE_S = 0.5

#: How often a worker checks that its driver is still alive.
_PARENT_POLL_S = 5.0

#: Exit code a worker uses when it retires because its driver disappeared. Distinct
#: from any signal and from a job's own failure, so a stray process's exit is legible.
_ORPHAN_EXIT_CODE = 3


class WorkerDied(RuntimeError):
    """A job's worker process died without returning a result."""


def _describe_exit(code: int | None) -> str:
    if code is None:
        return "worker still running (unreaped)"
    if code == _ORPHAN_EXIT_CODE:
        return "retired itself — its driver was gone"
    if code == -9:
        return "killed by SIGKILL (OOM killer?)"
    if code == -15:
        return "killed by SIGTERM"
    if code and code < 0:
        return f"killed by signal {-code}"
    return f"exit code {code}"


def _orphan_watchdog() -> None:
    """Retire this process as soon as its driver is gone. Runs on its own thread.

    ``os._exit`` rather than a clean shutdown, deliberately: there is nobody left to
    report to, and a normal exit would join the result queue's feeder thread, which
    can block indefinitely when nothing is draining the other end.
    """
    import multiprocessing

    while True:
        time.sleep(_PARENT_POLL_S)
        parent = multiprocessing.parent_process()
        if parent is None or not parent.is_alive():
            os._exit(_ORPHAN_EXIT_CODE)


def _native_worker(
    fn: Callable[[Any], Any],
    task_q: Any,
    res_q: Any,
    output_sink: str | None = None,
) -> None:
    """Worker body: pull one job at a time, return ``(idx, ok, payload)`` bytes.

    ``output_sink`` is a directory to route this process's stdout/stderr into —
    set only while the driver paints a live region. It is done HERE, at process
    start, rather than in ``worker_log_call``: that wrapper is applied only when
    the driver has a stage log open, so a fix hung off it silently does nothing
    for a webapp call, a test, or any dispatch without one.
    """
    import multiprocessing
    import pickle
    import queue as _queue
    import threading

    if output_sink:
        worker_output_sink(output_sink)

    threading.Thread(target=_orphan_watchdog, daemon=True).start()

    while True:
        try:
            item = task_q.get(timeout=_PARENT_POLL_S)
        except _queue.Empty:
            # Belt and braces with the watchdog above: an idle worker can also
            # notice here, and does so without waiting for the thread's next tick.
            parent = multiprocessing.parent_process()
            if parent is None or not parent.is_alive():
                return
            continue
        except (EOFError, OSError):
            return
        if item is None:
            return
        idx, job = item
        try:
            payload: tuple[int, bool, Any] = (idx, True, fn(job))
        except BaseException as exc:  # noqa: BLE001 - boundary: reported per job
            payload = (idx, False, exc)
        try:
            blob = pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL)
        except Exception as exc:  # noqa: BLE001 - besteffort: keep the job legible
            what = "result" if payload[1] else "exception"
            blob = pickle.dumps(
                (idx, False, RuntimeError(f"unpicklable {what}: {exc}")),
                protocol=pickle.HIGHEST_PROTOCOL,
            )
        res_q.put(blob)


def _run_jobs_native(
    jobs: list,
    fn: Callable[[Any], Any],
    *,
    cap: int,
    max_retries: int,
    backoff_s: float,
    cpu_threads: int = 1,
    accumulate_results: bool = True,
    on_result: Callable[[Any, Any], None] | None,
    progress_callback: ProgressCallback | None,
    relay: WorkerLogRelay | None = None,
    output_sink: str | None = None,
) -> tuple[list, list]:
    import multiprocessing
    import pickle
    import queue as _queue

    # [INV-15] spawn, never fork: this backend runs the GPU stages too, and a
    # forked child inherits a live CUDA context that then hangs or silently
    # degrades to CPU.
    ctx = multiprocessing.get_context("spawn")
    n = len(jobs)
    concurrency = _n_workers(n, cap=cap)

    results: list = []
    failures: list = []
    todo: list[int] = list(range(n))
    attempts: dict[int, int] = {}
    handled: set[int] = set()

    # worker slot: [process, task queue, assigned index or None, grace deadline]
    slots: list[list[Any]] = []
    res_q: Any = ctx.Queue()
    # A worker that dies is replaced, but not forever: every job may legitimately
    # kill its worker once per attempt, and nothing beyond that is a working box.
    respawn_ceiling = n * (max(0, max_retries) + 1) + concurrency + 4
    respawn_budget = respawn_ceiling

    def _spawn() -> list[Any]:
        task_q: Any = ctx.Queue()
        proc = ctx.Process(
            target=_native_worker,
            args=(fn, task_q, res_q, output_sink),
            daemon=False,
        )
        proc.start()
        return [proc, task_q, None, 0.0]

    def _record(idx: int, ok: bool, payload: Any) -> None:
        handled.add(idx)
        if ok:
            if accumulate_results:
                # The INDEX rides along so the return can be put back into job
                # order. See `_in_job_order`.
                results.append((idx, payload))
            if on_result is not None:
                on_result(jobs[idx], payload)
        else:
            failures.append((idx, (jobs[idx], payload)))
            _emit(progress_callback, f"[parallel] job {jobs[idx]!r} failed: {payload}")

    # The env cap has to be in place around EVERY spawn, including the respawns
    # inside the loop, so it is held for the whole dispatch. See _child_thread_env.
    try:
        with _child_thread_env(cpu_threads):
            slots = [_spawn() for _ in range(concurrency)]
            while len(handled) < n:
                # 1. Hand each idle worker one job.
                for slot in slots:
                    if slot[2] is None and todo and slot[0].is_alive():
                        idx = todo.pop(0)
                        slot[2] = idx
                        slot[3] = 0.0
                        slot[1].put((idx, jobs[idx]))

                # 2. Drain whatever has come back.
                try:
                    blob = res_q.get(timeout=0.05)
                except _queue.Empty:
                    blob = None
                except (EOFError, OSError):
                    blob = None
                if blob is not None:
                    idx, ok, payload = pickle.loads(blob)
                    for slot in slots:
                        if slot[2] == idx:
                            slot[2] = None
                            slot[3] = 0.0
                            break
                    if idx not in handled:
                        _record(idx, ok, payload)

                if relay is not None:  # see the drain note in _run_jobs_pool
                    relay.drain()

                # 3. Reap the dead. A worker that exited while holding a job gets a
                #    grace window first: its result may still be on the queue, and
                #    calling that a death would re-run a job that succeeded.
                now = time.monotonic()
                for pos, slot in enumerate(slots):
                    proc, _task_q, idx, deadline = slot
                    if proc.is_alive():
                        continue
                    if idx is not None:
                        if deadline == 0.0:
                            slot[3] = now + _EXIT_GRACE_S
                            continue
                        if now < deadline:
                            continue
                        proc.join(timeout=1.0)
                        why = _describe_exit(proc.exitcode)
                        attempts[idx] = attempts.get(idx, 0) + 1
                        if attempts[idx] <= max(0, max_retries):
                            _emit(
                                progress_callback,
                                f"[parallel] job {jobs[idx]!r} died ({why}); retry "
                                f"{attempts[idx]}/{max_retries}",
                            )
                            logger.warning(
                                "[parallel] job %r died (%s); retry %d/%d",
                                jobs[idx], why, attempts[idx], max_retries,
                            )
                            if backoff_s > 0:
                                time.sleep(backoff_s)
                            todo.append(idx)
                        else:
                            _record(idx, False, WorkerDied(f"worker died: {why}"))
                        # Release the assignment BEFORE the respawn budget is
                        # consulted. Without this a slot whose replacement is
                        # refused keeps pointing at the job it was holding, and the
                        # next pass through this block charges that job a second
                        # death — re-queueing an index already recorded, and
                        # appending a duplicate failure for it.
                        slot[2] = None
                        slot[3] = 0.0
                    else:
                        proc.join(timeout=1.0)
                    if respawn_budget <= 0:
                        continue
                    respawn_budget -= 1
                    # The dead worker's queue; a bounded fd leak otherwise.
                    with contextlib.suppress(Exception):
                        slot[1].close()
                    slots[pos] = _spawn()

                # 4. Nothing alive and nothing left to run: fail the remainder rather
                #    than spin. Only reachable once the respawn budget is spent.
                if not any(s[0].is_alive() for s in slots):
                    still = [i for i in range(n) if i not in handled]
                    if still and not any(s[2] is not None for s in slots):
                        for idx in still:
                            _record(
                                idx,
                                False,
                                WorkerDied(
                                    "no worker process survived; the box killed "
                                    f"{respawn_ceiling} of them"
                                ),
                            )
                        break
    finally:
        for slot in slots:
            proc, task_q = slot[0], slot[1]
            try:
                if proc.is_alive():
                    task_q.put(None)
            except Exception:  # noqa: BLE001 - cleanup: shutdown must not raise
                pass
        for slot in slots:
            proc = slot[0]
            proc.join(timeout=5.0)
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=2.0)
                if proc.is_alive():
                    proc.kill()
        if relay is not None:
            relay.drain()

    return _in_job_order(results), _in_job_order(failures)




























def _run_jobs_pool(
    jobs: list,
    fn: Callable[[Any], Any],
    *,
    backend: str,
    cap: int,
    max_retries: int,
    backoff_s: float,
    cpu_threads: int = 1,
    accumulate_results: bool = True,
    on_result: Callable[[Any, Any], None] | None,
    progress_callback: ProgressCallback | None,
    relay: WorkerLogRelay | None = None,
    output_sink: str | None = None,
) -> tuple[list, list]:
    from concurrent.futures import (
        ProcessPoolExecutor,
        ThreadPoolExecutor,
        as_completed,
    )
    from concurrent.futures.process import BrokenProcessPool

    executor_cls = ProcessPoolExecutor if backend == "process" else ThreadPoolExecutor
    # The thread-cap env has to be set before a child interpreter starts, not inside
    # it — see _child_thread_env. A ThreadPoolExecutor shares the driver's process
    # and its already-loaded pools, so the cap would be inert there anyway.
    env_cap = _child_thread_env(cpu_threads) if backend == "process" else nullcontext()
    # [INV-15] The process backend can carry a GPU stage, and a
    # GPU stage's run() has already initialised a CUDA context in the parent
    # (kernel warm-up / device probe). The POSIX default start method is "fork",
    # and forking a process that holds a live CUDA context corrupts it in the
    # child (hangs or silent CPU degradation). Force "spawn" so each worker builds
    # a fresh context. ThreadPoolExecutor takes no mp_context, so scope it to the
    # process backend only.
    extra_kwargs: dict[str, Any] = {}
    if backend == "process":
        import multiprocessing

        extra_kwargs["mp_context"] = multiprocessing.get_context("spawn")
        if output_sink:
            # The worker stdout/stderr sink, which this backend allocated and then
            # never installed. `native` redirects fd 1/2 inside
            # `_native_worker`; a pool worker has no such entry point, so the
            # redirect goes in the executor's `initializer` — the one hook that
            # runs in the child before any job does. Without it a process-backend
            # stage still let a C library write at fd 1/2 straight through the
            # live region (14/15/10 orphaned panel frames measured), and
            # `own_sink` was created, drained empty and removed, which looks exactly
            # like "no worker wrote anything".
            #
            # The thread backend is deliberately excluded: its workers ARE the
            # driver process, so redirecting fd 1/2 there would take the
            # driver's own terminal with them.
            extra_kwargs["initializer"] = worker_output_sink
            extra_kwargs["initargs"] = (output_sink,)
    n = len(jobs)
    results: list = []
    failures: list = []
    handled: set = set()  # indices that are done (ok) or recorded-failed
    attempts = 0
    # Set once the concurrent retries are spent: run the remainder one job per
    # pool so a worker death is attributable. See the block below.
    isolate = False

    with env_cap:
        while True:
            remaining = [i for i in range(n) if i not in handled]
            if not remaining:
                break

            # ISOLATION MODE ([INV-25]). A broken pool does not say WHICH job
            # killed it, so requeueing the remainder feeds the killer back in. Once
            # retries are spent, run ONE JOB PER POOL: the culprit is attributed and
            # every sibling completes.
            if isolate:
                i = remaining[0]
                try:
                    with executor_cls(max_workers=1, **extra_kwargs) as executor:
                        res = executor.submit(fn, jobs[i]).result()
                except BrokenProcessPool as exc:
                    # A job that dies ALONE is a bad job, not a loaded box — so the
                    # culprit is now identified and the rest may go back to running
                    # concurrently. Without this the whole remainder stays serial: on a
                    # 60-position stage a single OOM would cost hours. If the real cause
                    # WAS memory pressure, the job alone will simply succeed and we keep
                    # isolating, which is the correct degrade for that case.
                    isolate = False
                    failures.append((i, (jobs[i], exc)))
                    handled.add(i)
                    _emit(
                        progress_callback,
                        f"[parallel] job {jobs[i]!r} killed its worker on its own "
                        f"({type(exc).__name__}); resuming concurrent execution for the "
                        f"remaining {len(remaining) - 1} job(s)",
                    )
                    continue
                except Exception as exc:  # noqa: BLE001 — recorded per job
                    failures.append((i, (jobs[i], exc)))
                    handled.add(i)
                    continue
                finally:
                    if relay is not None:
                        relay.drain()
                if accumulate_results:
                    results.append((i, res))
                handled.add(i)
                if on_result is not None:
                    on_result(jobs[i], res)
                continue

            n_workers = _n_workers(len(remaining), cap=cap)
            try:
                with executor_cls(max_workers=n_workers, **extra_kwargs) as executor:
                    fut_to_idx = {executor.submit(fn, jobs[i]): i for i in remaining}
                    for fut in as_completed(fut_to_idx):
                        idx = fut_to_idx[fut]
                        if relay is not None:   # see the drain note in _run_jobs_ray
                            relay.drain()
                        try:
                            res = fut.result()
                        except BrokenProcessPool:
                            raise  # poisoned pool → outer handler rebuilds + requeues
                        except Exception as exc:  # noqa: BLE001 — recorded per job
                            failures.append((idx, (jobs[idx], exc)))
                            handled.add(idx)
                            continue
                        if accumulate_results:
                            results.append((idx, res))
                        handled.add(idx)
                        if on_result is not None:
                            on_result(jobs[idx], res)
            except BrokenProcessPool as exc:
                attempts += 1
                still = [i for i in range(n) if i not in handled]
                if attempts > max(0, max_retries):
                    # Was: fail every remaining job with the pool's exception. That
                    # blamed N jobs for one job's death and lost the work of the
                    # innocent ones. Now: drop to one-job-per-pool and let the
                    # remainder finish, attributing the break to whoever earns it.
                    isolate = True
                    _emit(
                        progress_callback,
                        f"[parallel] worker pool broke {attempts}x; isolating the "
                        f"remaining {len(still)} job(s) — one per pool, so a crash is "
                        f"charged to the job that caused it",
                    )
                    logger.warning(
                        "[parallel] pool broke %d time(s) (%s); isolating %d remaining job(s)",
                        attempts, type(exc).__name__, len(still),
                    )
                    continue
                _emit(
                    progress_callback,
                    f"[parallel] worker pool broke (OOM?); requeueing {len(still)} "
                    f"job(s) after {backoff_s:.0f}s (attempt {attempts}/{max_retries})",
                )
                if backoff_s > 0:
                    time.sleep(backoff_s)
    return _in_job_order(results), _in_job_order(failures)

@contextmanager
def _child_thread_env(n: int) -> Generator[None, None, None]:
    """Hold the thread-cap env vars at ``n`` while worker processes are spawned.

    ``_cap_worker_cpu_threads`` sets these vars *inside* the worker, which is too
    late for the one library that matters most: a spawned child unpickles ``fn``,
    that import chain pulls in ``friendchip`` and therefore **numpy**, and OpenBLAS
    reads ``OPENBLAS_NUM_THREADS`` when it loads. By the time the worker body runs,
    its BLAS pool already exists at ``cpu_count()`` threads and the env var it then
    sets is inert.

    Measured 2026-08-20 on this 24-core box, one 1400x1400 matmul:

        no cap                       14 ms   406 GFLOPS
        env set BEFORE interpreter   25 ms   216 GFLOPS   <- capped, as intended
        env set AFTER numpy import   13 ms   407 GFLOPS   <- NOT capped

    So [INV-19] was pinning torch/cv2/numba and silently missing BLAS, and 8 workers
    each ran a 24-thread BLAS pool: 192 threads on 24 cores. End to end, 48 BLAS
    jobs at cap 8 took **5.2 s** unpinned against **0.62 s** pinned — the
    oversubscription cost 8x, and on a shared box it is other people's cores too.

    A spawned child inherits the parent's environment, so setting the vars HERE —
    around the spawn, restored afterwards — is what makes the cap bind. The
    worker-side call stays: it still catches torch/cv2/numba, and it is the only
    lever on the GPU path where the worker sizes itself.
    """
    n = max(1, int(n))
    prior = {var: os.environ.get(var) for var in THREAD_ENV_VARS}
    os.environ.update({var: str(n) for var in THREAD_ENV_VARS})
    try:
        yield
    finally:
        for var, was in prior.items():
            if was is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = was


def _pinned_call(job: Any, *, _fn: Callable[[Any], Any], _cpu_threads: int) -> Any:
    """Pin the worker's CPU thread pools to a fair core-share, then run ``_fn``.

    The CPU-path analogue of the GPU stages' ``_apply_worker_caps`` ([INV-19]). A
    multi-process CPU stage runs N workers, each a separate process whose
    numpy/BLAS/numba pools would otherwise each grab *all* cores → ``N × cores``
    oversubscription that thrashes the box and starves other users.
    ``run_jobs_parallel`` wraps every native/process CPU job in this so N workers
    pack the cores with no oversubscription. GPU jobs pin inside their own worker
    (``_apply_worker_caps``) and are not wrapped. Note this is only HALF the lever:
    it cannot bind BLAS, which read its thread count when numpy loaded — see
    ``_child_thread_env``. Module-level so the partial that binds
    ``_fn``/``_cpu_threads`` stays picklable for the spawn path.
    """
    _cap_worker_cpu_threads(_cpu_threads)
    return _fn(job)

def _reporting_call(job: Any, *, _fn: Callable[[Any], Any], _paths: dict[str, str]) -> Any:
    """Bind the worker's ``report_job_progress`` calls to this job's counter file.

    The intra-job analogue of ``_pinned_call``: wraps every job so a runner deep
    inside ``_fn`` can stream ``k/N`` to the live dashboard without threading a
    channel through its own signature. Module-level so the partial stays picklable
    for the spawn/cloudpickle path. A job whose label has no counter (or a worker
    that never reports) simply renders no bar.
    """
    with job_progress(_paths.get(_job_label(job))):
        return _fn(job)


def run_jobs_parallel(
    jobs: list | tuple,
    fn: Callable[[Any], Any],
    *,
    config: Mapping[str, Any] | None = None,
    num_gpus: float = 0.0,
    ram_per_job_bytes: int | None = None,
    max_retries: int | None = None,
    backend: str | None = None,
    cap: int | None = None,
    on_result: Callable[[Any, Any], None] | None = None,
    progress_callback: ProgressCallback | None = None,
    dashboard_title: str | None = None,
    accumulate_results: bool = True,
    result_failure: Callable[[Any], str | None] | None = None,
) -> tuple[list, list]:
    """Run ``fn`` over ``jobs`` in parallel; return ``(results, failures)``.

    ``results`` is the list of successful return values **in job order** —
    not completion order, which is what it used to be and what made three
    analysis stages irreproducible run to run (see :func:`_in_job_order`).
    ``failures`` is a list of ``(job, exception)`` tuples, ordered the same way.
    See the module-section comment above for backend semantics and the
    purity/picklability contract.

    ``ram_per_job_bytes`` opts a stage into RAM-adaptive concurrency (the host-RAM
    analogue of the GPU ``_auto_gpu_jobs`` path): the effective concurrency is
    sized to ``available_RAM × compute.ram_headroom_frac ÷ ram_per_job_bytes``,
    which tightens ``cap``. This is how a CPU-path stage scales to the box instead
    of a fixed worker count; ``None`` keeps the legacy ``cap`` sizing.

    ``cap`` is the concurrency: the number of worker processes/threads. Every
    backend honours it, and it is the ONLY admission lever — there is no separate
    scheduler to re-derive it from a memory or CPU request.

    ``num_gpus`` no longer requests a resource from a scheduler; it declares that
    this dispatch runs on the GPU, so the worker owns its own caps
    (``_apply_worker_caps``, [INV-14]/[INV-17]) and the CPU-path pinning below
    stands aside.

    ``accumulate_results=False`` discards return values instead of retaining them on
    the driver — for a caller that binds ``_, failures = …`` or collects through
    ``on_result``.

    ``result_failure`` is for a job that RETURNS its failure rather than raising
    (bio2tiff's position: one bad channel must not re-run the whole position): given
    a result, it answers a message when that result is a failure, and the dashboard
    marks the job failed with it instead of done. Cosmetic only — the result is
    still a result, and the caller still owns what it means.

    Args:
        jobs: The work items, one call of ``fn`` each; each must pickle for the
            multi-process backends. Empty returns ``([], [])`` at once.
        fn: The job callable, ``fn(job) -> result``; module-level (or a
            ``functools.partial`` of one) so it pickles, and idempotent, since a
            job whose worker died is run again.
        config: The experiment config; the ``compute`` section is read
            (``backend``, ``max_retries``, ``retry_backoff_s``,
            ``ram_headroom_frac``, ``ram_reserve_gb``, ``max_cpus``,
            ``max_ram_gb``). ``None`` or a missing key takes this function's own
            fallback, not ``default_config()``'s: in particular no RAM reserve
            (0 GB, where the config default is 8).
        num_gpus: Non-zero declares a GPU dispatch: the worker applies its own
            caps (``_apply_worker_caps``) and the driver's per-job CPU pinning
            wrap is skipped; the spawn-time thread env vars (cores divided by
            workers) still apply on ``native`` and ``process``.
        ram_per_job_bytes: The estimated peak host RAM of one job, in bytes;
            sizes concurrency to the free RAM. ``None`` or ``<= 0`` sizes by
            ``cap`` alone.
        max_retries: How many times a job whose worker died is re-run before it
            counts as failed (on ``process``, how many times a broken pool is
            retried before the remaining jobs run one per pool); ``None`` reads
            ``compute.max_retries`` (default 1).
        backend: ``"native"`` (default), ``"process"``, ``"thread"`` or
            ``"serial"``; ``None`` or blank falls back to the
            ``FRIENDCHIP_PARALLEL_BACKEND`` environment variable, then
            ``compute.backend``. An unknown value warns and runs ``"native"``.
        cap: The most workers to run at once, always clamped to the cores the
            allocation allows; ``None`` is 4, or the RAM-derived count when
            ``ram_per_job_bytes`` is given and free RAM can be probed.
        on_result: ``on_result(job, result)``, called on the driver's main
            thread as each job succeeds.
        progress_callback: Receives the dispatcher's progress lines; never
            shipped into workers.
        dashboard_title: The live dashboard's heading; ``None`` is
            ``"<n> job(s)"``.
        accumulate_results: ``False`` discards return values on the driver, so
            ``results`` comes back empty.
        result_failure: ``result_failure(result) -> message | None`` for a job
            that returns its failure; a message marks the job failed on the
            dashboard only.
    """
    jobs = list(jobs)
    if not jobs:
        return [], []

    compute = _section(config or {}, "compute")
    backend = _resolve_backend(backend, compute)
    # A NaN or infinite count raised inside `int()`; an infinite backoff raised
    # inside `time.sleep()` at the first retry, mid-dispatch. Each is
    # named, read as 1 and 5.
    if max_retries is None:
        max_retries = int(
            _finite_or(
                _compute_number(compute, "max_retries", 1),
                "max_retries",
                1,
                noun="a retry count",
            )
        )
    backoff_s = _finite_or(
        _compute_number(compute, "retry_backoff_s", 5),
        "retry_backoff_s",
        5,
        noun="a backoff",
    )

    # RAM-adaptive admission: derive a ceiling from free host RAM and tighten
    # ``cap`` to it; the estimate governs admission only, workers own their peak.
    # An explicit cap is honoured; an absent one gets ``_DEFAULT_CAP`` EXCEPT when
    # RAM sizing is requested, where a blind default would override the derived estimate.
    explicit_cap = cap is not None
    cap = _DEFAULT_CAP if cap is None else int(cap)

    # The config core ceiling binds BEFORE anything else sizes the dispatch
    # ([INV-20]). `_n_workers` clamps by `_effective_cpu_count()` with NO config,
    # so it sees the allocation but not `compute.max_cpus` — and the two backends
    # call it again themselves, from `cap` alone. An explicit `cap=8` beside
    # `max_cpus=2` therefore spawned eight workers, each pinned to one thread: the
    # ceiling was applied to each worker's thread budget and to nothing
    # else.
    # A cap is an upper bound on concurrency, never permission to
    # exceed the configured core ceiling, so clamping `cap` here — the one value
    # every backend is handed — is what makes the single resolved concurrency real.
    cores = _effective_cpu_count(config)
    cap = max(1, min(cap, cores))

    ram_cap: int | None = None
    if ram_per_job_bytes and ram_per_job_bytes > 0:
        avail = _host_available_bytes(config)
        if avail:
            headroom, reserve = _ram_admission(config)
            # Let the RAM estimate bind when no call site named a ceiling: bound by
            # the job count and the allocation's cores ([INV-20]), not by 4.
            ram_ceiling = cap if explicit_cap else max(
                1, min(len(jobs), cores)
            )
            ram_cap = _auto_ram_jobs(
                ram_per_job_bytes,
                ceiling=ram_ceiling,
                n_jobs=len(jobs),
                headroom_frac=headroom,
                reserve_bytes=reserve,
                available_bytes=avail,
            )
            cap = max(1, min(ram_ceiling, ram_cap))
            # Report the lever that actually binds, and only that one. Under Ray
            # this line had to choose between four different admission mechanisms
            # and got it wrong in the common case — measured 2026-08-03, it printed
            # `ram_cap=4` beside `memory=2048MiB/worker` while 20 tasks ran, and a
            # reader who (correctly) takes the first number as the concurrency was
            # wrong by 5x. With one scheduler there is one number.
            logger.info(
                "[parallel] RAM-adaptive: backend=%s jobs=%d avail=%.1fGiB "
                "budget=%.0fMiB headroom=%.2f → effective cap=%d",
                backend, len(jobs), avail / 2**30,
                int(ram_per_job_bytes) / 2**20, headroom, cap,
            )

    # Concurrency is now a single number on every backend: the worker count.
    concurrency = _n_workers(len(jobs), cap=cap)
    child_cpu_threads = max(1, cores // max(1, concurrency))

    # CPU-path thread pinning ([INV-19]): on a multi-process backend each worker is
    # a separate process whose numpy/BLAS/numba pools would each grab all cores →
    # N×cores oversubscription that thrashes the box (the CPU analogue of the GPU
    # stages' [INV-17] problem). Pin every worker to cores ÷ concurrency so N workers
    # pack the cores. GPU jobs (num_gpus>0) pin in their own worker via
    # _apply_worker_caps, so they're skipped here. thread/serial are single-process →
    # no cross-process oversubscription, also skipped.
    if not num_gpus and backend in ("native", "process"):
        fn = partial(_pinned_call, _fn=fn, _cpu_threads=child_cpu_threads)

    # Live terminal dashboard (Feature 4): purely cosmetic, main-process +
    # real-TTY only, driven from the main-thread on_result/progress path plus the
    # workers' own ``report_job_progress`` counters. ``None`` off a terminal
    # (SLURM batch, SSH pipe, nohup, tests) → the plain path below runs unchanged.
    # It never affects job execution. A webapp-started run DOES get one: the webapp
    # runs stages in a thread of the Flask process, so it renders into the shell
    # that launched the server — never the browser, which sees only the SSE log.
    dashboard = make_dashboard(jobs, title=dashboard_title or f"{len(jobs)} job(s)")
    if dashboard is not None:
        fn = partial(_reporting_call, _fn=fn, _paths=dashboard.progress_paths())

    # Relay worker-side log records into the stage log: a spawned worker inherits
    # no handler, so the stage log would hold only the driver's lines. Skipped for
    # thread/serial (same process — lines would double). Applied OUTERMOST.
    relay = make_worker_log_relay() if backend in ("native", "process") else None
    # Where a worker's stdout/stderr FDs go while a live region owns the terminal.
    # A worker writing at fd 1/2 mid-job shifts the screen under rich's cursor
    # arithmetic and strands a panel frame per write — measured 14/15/10
    # orphaned frames over three runs, and 0 with this. Reuse the relay's
    # directory when there is one, so the output lands in the very file the relay
    # already drains into the stage log; otherwise take a temp dir of our own and
    # drain it below, because discarding a library's message is not acceptable.
    output_sink: str | None = None
    own_sink: str | None = None
    # Ask THIS dispatch's dashboard, not the global registry. `make_dashboard`
    # above only CONSTRUCTS it — `_alive` is not set until `with dashboard:`
    # further down, so `terminal_overlay_active()` answers False here and every
    # protection below silently switched itself off in production. It worked in
    # a demo only because the demo entered the dashboard before calling in.
    # A source-level test could not see this; the cover is behavioural.
    painting = (dashboard is not None and dashboard.will_render()) or (
        terminal_overlay_active()
    )
    if backend in ("native", "process") and painting:
        if relay is not None:
            output_sink = relay.dir
        else:
            import tempfile

            own_sink = tempfile.mkdtemp(prefix=f"friendchip-worker-out-{os.getpid()}-")
            output_sink = own_sink
    if relay is not None:
        # The console level is read HERE, on the driver, and shipped in: the
        # worker cannot see the driver's RichHandler, and reading it worker-side
        # would answer from whatever a dependency's `basicConfig` left behind —
        # which is the asymmetry this replaces.
        fn = partial(
            worker_log_call,
            _fn=fn,
            _dir=relay.dir,
            _driver_pid=os.getpid(),
            # None when a live dashboard owns the terminal: the replica handler
            # this level installs writes to the worker's inherited stderr, which
            # shares no lock with the driver's rich Live and corrupts its erase
            # arithmetic. The lines are not lost — the worker's FILE
            # handler still records them and the relay drains it into the stage
            # log, which is where a dispatch's worker output belongs anyway.
            _console=None if painting else driver_console_level(),
        )

    def _dispatch(
        _on_result: Callable[[Any, Any], None] | None,
        _progress: ProgressCallback | None,
    ) -> tuple[list, list]:
        nonlocal backend
        # _resolve_backend() set a non-None backend above; the nonlocal re-widens
        # it to the parameter's str|None for the type checker, so re-narrow here.
        assert backend is not None
        if backend == "native":
            return _run_jobs_native(
                jobs,
                fn,
                cap=cap,
                cpu_threads=child_cpu_threads,
                max_retries=max_retries,
                backoff_s=backoff_s,
                accumulate_results=accumulate_results,
                on_result=_on_result,
                progress_callback=_progress,
                relay=relay,
                output_sink=output_sink,
            )

        if backend == "serial":
            return _run_jobs_serial(
                jobs,
                fn,
                accumulate_results=accumulate_results,
                on_result=_on_result,
                progress_callback=_progress,
            )

        return _run_jobs_pool(
            jobs,
            fn,
            backend=backend,
            cap=cap,
            output_sink=output_sink,
            cpu_threads=child_cpu_threads,
            max_retries=max_retries,
            backoff_s=backoff_s,
            accumulate_results=accumulate_results,
            on_result=_on_result,
            progress_callback=_progress,
            relay=relay,
        )

    try:
        return _run_dispatch(
            _dispatch, dashboard, on_result, progress_callback, result_failure
        )
    finally:
        # Our own sink (no stage log to relay into): surface whatever the workers
        # printed now that the live region is down, then remove it. Silence here
        # would trade a cosmetic bug for a lost message.
        if own_sink is not None:
            with contextlib.suppress(Exception):
                import shutil as _sh
                from pathlib import Path as _P

                for entry in sorted(_P(own_sink).glob("worker-*.log")):
                    text = entry.read_text(errors="replace").strip()
                    if text:
                        logger.info("[worker output] %s:\n%s", entry.name, text)
                _sh.rmtree(own_sink, ignore_errors=True)

        # One last drain, then drop the directory. In the `finally` so a raising
        # dispatch still lands what its workers wrote before it broke.
        if relay is not None:
            relay.close()


def _run_dispatch(
    _dispatch: Callable[
        [Callable[[Any, Any], None] | None, ProgressCallback | None], tuple[list, list]
    ],
    dashboard: Any,
    on_result: Callable[[Any, Any], None] | None,
    progress_callback: ProgressCallback | None,
    result_failure: Callable[[Any], str | None] | None = None,
) -> tuple[list, list]:
    if dashboard is None:
        return _dispatch(on_result, progress_callback)

    with dashboard:
        def _dash_on_result(job: Any, res: Any) -> None:
            if on_result is not None:
                on_result(job, res)
            message = result_failure(res) if result_failure is not None else None
            if message:
                dashboard.on_error(job, message)
            else:
                dashboard.on_result(job, res)

        def _dash_progress(msg: str) -> None:
            if progress_callback is not None:
                progress_callback(msg)
            dashboard.log(msg)

        results, failures = _dispatch(_dash_on_result, _dash_progress)
        # Backends record failures without an on_result call, so mark the failed
        # rows for the final frame + summary (they showed live in the event tail).
        for job, exc in failures:
            dashboard.on_error(job, exc)
        return results, failures
