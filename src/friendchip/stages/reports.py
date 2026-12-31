from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import socket
import subprocess
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from friendchip.config.adapters import source_directory
from friendchip.config.store import save_json_atomic, utc_now_iso
from friendchip.io.install import checkout_root
from friendchip.io.names import name_list
from friendchip.stages.base import StageResult, is_disabled

logger = logging.getLogger("friendchip.stages")

#: Where a stage's per-run REPORT lands. Named `reports/`, not `checkpoints/`,
#: because it is a reporting artifact and nothing may consult it to decide
#: whether work needs doing — resume is decided from a record co-located with
#: the outputs ([INV-21]). The old name
#: invited exactly that confusion, and a stage skipping on a sibling
#: "checkpoint" was a real data-loss bug.
REPORT_ROOT = ".friendchip/reports"

#: Pre-R4 location. Read-only: an experiment processed before the rename keeps
#: showing its status rows instead of appearing unrun.
LEGACY_CHECKPOINT_ROOT = ".friendchip/checkpoints"

# Back-compat alias for anything importing the old name.


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def report_directory(config: Mapping[str, Any]) -> Path | None:
    """Where an experiment's stage reports lie, or ``None`` with no source directory.

    Args:
        config: The experiment config.
    """
    source_dir_text = source_directory(config)
    if not source_dir_text:
        return None
    return Path(source_dir_text).expanduser() / REPORT_ROOT


def legacy_report_directory(config: Mapping[str, Any]) -> Path | None:
    """Where older versions kept an experiment's stage reports, or ``None`` with no
    source directory. Read, never written.

    Args:
        config: The experiment config.
    """
    source_dir_text = source_directory(config)
    if not source_dir_text:
        return None
    return Path(source_dir_text).expanduser() / LEGACY_CHECKPOINT_ROOT


# Back-compat alias.
checkpoint_directory = report_directory


# ---------------------------------------------------------------------------
# Partial-scope runs (SLURM arrays): N tasks each running `--positions PosNN`
# would overwrite one <stage>.json, so a partial process writes its own shard,
# keyed by the POSITIONS covered (not SLURM_ARRAY_TASK_ID — works off-cluster too).

#: Set by the CLI when --positions narrowed THIS run; None for a whole-stage run.
#: Process-global on purpose — it is a property of the invocation, not of a call.
_RUN_SCOPE: tuple[str, ...] | None = None


def set_run_scope(positions: Sequence[str] | None) -> None:
    """Declare that this process covers only *positions* of whatever stage it runs.

    Only the CLI can know this. The config alone cannot: a narrowed run and a
    one-position experiment have identical ``positions.selected``, and treating
    the second as partial would shard every small experiment for no reason.

    Args:
        positions: The position names this process covers (``Pos03``). ``None`` or empty
            means the whole experiment: ``<stage>.json``, or a per-task shard in a SLURM
            array.
    """
    global _RUN_SCOPE
    cleaned = tuple(str(p).strip() for p in (positions or ()) if str(p).strip())
    _RUN_SCOPE = cleaned or None


def clear_run_scope() -> None:
    """Forget the scope. For tests, and for a process that runs more than one stage."""
    global _RUN_SCOPE
    _RUN_SCOPE = None


def _env_int(name: str) -> int | None:
    """An integer SLURM variable, or None when unset or not an integer."""
    try:
        return int(os.environ.get(name, ""))
    except ValueError:
        return None


def _array_task_id() -> int | None:
    """This SLURM array task's index, or None when not in an array."""
    return _env_int("SLURM_ARRAY_TASK_ID")


#: The scope key each SLURM array variable is recorded under. Task ids need not
#: start at 0 or 1, and `--array=0-12:4` steps, so the bounds and the step are kept
#: beside the count.
_ARRAY_SIZE_ENV = (
    ("array_job_id", "SLURM_ARRAY_JOB_ID"),
    ("array_task_count", "SLURM_ARRAY_TASK_COUNT"),
    ("array_task_min", "SLURM_ARRAY_TASK_MIN"),
    ("array_task_max", "SLURM_ARRAY_TASK_MAX"),
    ("array_task_step", "SLURM_ARRAY_TASK_STEP"),
)


def current_run_scope() -> dict[str, Any] | None:
    """What part of a stage this process covers, or None for "all of it".

    An array task with no declared positions is STILL partial — SLURM_ARRAY_TASK_ID
    is proof that siblings exist, even if this task never learned their names.
    Every array task also records its array's size, with or without
    ``--positions``, so `status` can name a sibling that never wrote a report and tell one array from another; a variable that is
    unset or not an integer is left out.
    """
    task_id = _array_task_id()
    if _RUN_SCOPE is None and task_id is None:
        return None
    scope: dict[str, Any] = {"positions": list(_RUN_SCOPE or ())}
    if task_id is not None:
        scope["array_task_id"] = task_id
        for key, env in _ARRAY_SIZE_ENV:
            value = _env_int(env)
            if value is not None:
                scope[key] = value
    return scope


#: The report key naming the array tasks whose reports this shard replaced. A
#: re-run writes over the shard of the same positions (or task number), and with it
#: went the proof that the first array's task had reported, and how it ended:
#: `status` would call that task lost, and a complete array incomplete.
EARLIER_ARRAY_TASKS = "earlier_array_tasks"


def _earlier_array_tasks(path: Path, scope: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The array tasks whose reports a write of *scope* to *path* replaces.

    Those the report there names already, and the task that wrote it. A task's own
    first ("started") record is not an earlier one.
    """
    data = _read_report(path)
    if data is None:
        return []
    listed = data.get(EARLIER_ARRAY_TASKS)
    earlier = (
        [dict(e) for e in listed if isinstance(e, Mapping)]
        if isinstance(listed, list)
        else []
    )
    replaced = data.get("scope")
    if isinstance(replaced, Mapping) and replaced.get("array_job_id") is not None:
        keys = ("array_task_id", *(key for key, _env in _ARRAY_SIZE_ENV))
        entry = {key: replaced[key] for key in keys if key in replaced}
        for key in ("return_code", "checkpoint", "updated_at"):
            entry[key] = data.get(key)
        proc = data.get("process")
        if isinstance(proc, Mapping) and "started_at" in proc:
            entry["started_at"] = proc["started_at"]
        earlier.append(entry)
    own = (scope.get("array_job_id"), scope.get("array_task_id"))
    return [
        e for e in earlier if (e.get("array_job_id"), e.get("array_task_id")) != own
    ]


def _scope_slug(scope: Mapping[str, Any]) -> str:
    """A filesystem-safe, deterministic key for one partial scope.

    Deterministic because the same task writes twice — "started", then the result —
    and the second must land on the first, or a killed task leaves a stale
    "started" shard beside its own result.
    """
    positions = [str(p) for p in scope.get("positions") or ()]
    if positions:
        safe = [re.sub(r"[^A-Za-z0-9]+", "", p) for p in sorted(positions)]
        joined = "-".join(s for s in safe if s)
        if joined and len(joined) <= 60:
            return joined
        digest = hashlib.sha1("|".join(sorted(positions)).encode()).hexdigest()[:12]
        return f"{joined[:40]}-{digest}" if joined else digest
    task_id = scope.get("array_task_id")
    return f"task{task_id}"


def stage_report_path(config: Mapping[str, Any], stage: str) -> Path | None:
    """Where this stage's report is WRITTEN — a shard when the run is partial.

    Args:
        config: The experiment config; only its ``source_directory`` is read, and
            ``None`` comes back when it is unset.
        stage: The stage name, as the report file is named (``segmentation``).
    """
    root = report_directory(config)
    if root is None:
        return None
    scope = current_run_scope()
    if scope is None:
        return root / f"{stage}.json"
    return root / f"{stage}.scope-{_scope_slug(scope)}.json"


def whole_stage_report_path(config: Mapping[str, Any], stage: str) -> Path | None:
    """The unsharded ``<stage>.json``, whatever this process's scope is.

    Args:
        config: The experiment config; only its ``source_directory`` is read, and
            ``None`` comes back when it is unset.
        stage: The stage name, as the report file is named (``segmentation``).
    """
    root = report_directory(config)
    if root is None:
        return None
    return root / f"{stage}.json"


def existing_stage_report_path(config: Mapping[str, Any], stage: str) -> Path | None:
    """Where this stage's report can be READ from — new location, else legacy.

    Readers use this so an experiment processed before the rename still renders
    its status. Writers always use the new path; nothing migrates files, because
    a report is regenerated by the next run anyway.

    Args:
        config: The experiment config; only ``source_directory`` is read. Unset gives
            ``None``; otherwise the new path is returned even when neither file exists.
        stage: The stage name, as the report file is named (``segmentation``).
    """
    current = whole_stage_report_path(config, stage)
    if current is not None and current.is_file():
        return current
    legacy_root = legacy_report_directory(config)
    if legacy_root is not None:
        legacy = legacy_root / f"{stage}.json"
        if legacy.is_file():
            return legacy
    return current


def _psutil() -> Any | None:
    """psutil or None. Every liveness probe degrades to "cannot tell" without it."""
    try:
        import psutil
    except ImportError:
        return None
    return psutil


def _process_start_time(pid: int) -> float | None:
    """Epoch seconds when `pid` started, or None if it is gone / unreadable.

    The pid ALONE cannot identify a process: pids are recycled, so a stale record
    would eventually name somebody else's shell and report a dead stage as live.
    """
    psutil = _psutil()
    if psutil is None:
        return None
    try:
        return float(psutil.Process(pid).create_time())
    except (psutil.Error, OSError):
        return None


def _process_identity() -> dict[str, Any]:
    """Who is writing this report, so a reader can tell RUNNING from KILLED.

    ``return_code: null`` is true of a stage the OOM killer stopped AND of one that
    simply has not finished yet, and the record could not tell them apart — so
    ``friendchip status`` called every healthily-running stage "never finished",
    on every stage in turn, during a normal run. A check whose whole job
    is to surface a silent kill cannot afford to cry wolf: that is how the real one
    gets waved away.

    REPORTING ONLY. [INV-21] forbids any runner reading ``.friendchip/reports/`` to
    decide work — this is for a human and for ``friendchip status``, never resume.
    """
    identity: dict[str, Any] = {"pid": os.getpid(), "host": socket.gethostname()}
    started = _process_start_time(os.getpid())
    if started is not None:
        identity["started_at"] = started
    identity.update(_checkout_identity())
    return identity


def _checkout_identity() -> dict[str, Any]:
    """Which FriendChip checkout and Pixi environment wrote this report.

    A session opened in an experiment directory cannot run ``friendchip status``
    without knowing which checkout to point Pixi at (``pixi run --manifest-path
    <checkout>/pixi.toml``); the plugin's SessionStart hook reads this so it need
    not ask or guess.

    ``manifest`` is the one Pixi was pointed at — literally what
    ``--manifest-path`` needs — and, outside ``pixi run``, the ``pixi.toml``
    beside the imported package when there is one, else ``None``: never a guess.
    In a worktree borrowing another checkout's env the two can differ; the
    manifest is recorded and ``friendchip_version`` carries the rest.

    REPORTING ONLY ([INV-21]). The path is a fact about the WRITING machine: a
    reader checks it exists before using it (a report staged in from elsewhere
    names a path that may not exist here; ``report_checkouts``).
    """
    manifest: str | None = None
    for var in ("PIXI_WORKSPACE_MANIFEST", "PIXI_PROJECT_MANIFEST"):
        value = os.environ.get(var)
        if value:
            manifest = str(Path(value).expanduser().resolve())
            break
    if manifest is None:
        candidate = Path(__file__).resolve().parents[3] / "pixi.toml"
        if candidate.is_file():
            manifest = str(candidate)
    return {
        "manifest": manifest,
        "pixi_env": os.environ.get("PIXI_ENVIRONMENT_NAME") or None,
        **code_stamp(),
    }


#: The key under which a split's resume record names the code that wrote its
#: outputs (`code_stamp`).
CODE_STAMP_KEY = "written_by"


def code_stamp() -> dict[str, Any]:
    """``{friendchip_version, commit, dirty}`` of the code running now.

    The one reading of the running code, for a stage report's ``process`` block
    and for the record a stage keeps beside a split's outputs, under
    `CODE_STAMP_KEY`: what `friendchip status` reads to name a split kept from
    another version (`splits_from_other_code`). ``commit`` and ``dirty`` are
    None outside a git checkout (`_git_state`); the version is always there.

    PROVENANCE ONLY: never a fingerprint input, so recording it redoes nothing
    and a split kept under the same inputs and settings stays kept.
    """
    from friendchip import __version__

    commit, dirty = _git_state(_package_dir())
    return {"friendchip_version": __version__, "commit": commit, "dirty": dirty}


def _package_dir() -> Path:
    """Where the executing ``friendchip`` package lives (a test seam)."""
    return Path(__file__).resolve().parents[1]


#: What "dirty" means: tracked changes or new files under the code and the lock,
#: nothing else. Plain ``git status`` is dirty on this repo all the time because
#: ``.beads/issues.jsonl`` is re-exported without any code change, which would
#: make the flag useless as a statement about the code that ran.
_DIRTY_PATHSPEC = ("src", "pixi.lock", "pixi.toml")


def _run_git(args: list[str], cwd: Path) -> str | None:
    """stdout of one git call, or None on any failure (absent git, timeout, rc).

    git refuses a repository another account owns ("dubious ownership"), which is
    what a shared install is to everyone but its owner, whose reports would then
    lose the commit. The one checkout this code is already being executed from is
    named safe for this call alone; no git setting is written.
    """
    # A GIT_DIR in the environment would override where we point git.
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
    }
    try:
        done = subprocess.run(
            ["git", "-c", f"safe.directory={checkout_root()}", *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


@lru_cache(maxsize=4)
def _git_state(source_dir: Path) -> tuple[str | None, bool | None]:
    """The full HEAD sha and dirty flag of the checkout ``source_dir`` belongs to.

    Resolved from the PACKAGE's own directory, never the cwd (the cwd is an
    experiment directory and may itself sit in another git repository). The
    package must be a tracked file of the repo found: an installed copy under a
    project's ignored ``.pixi``/venv would otherwise report that project's HEAD.
    A linked worktree's ``.git`` is a file; ``git -C`` handles it. Anything
    unavailable is ``(None, None)``, never an error: an installed package with
    no repository is a normal case. Cached once per process, since ``status``
    over a large tree is not free and the checkout does not move under a run.

    REPORTING ONLY ([INV-21]).
    """
    top = _run_git(["rev-parse", "--show-toplevel"], source_dir)
    if not top or not top.strip():
        return None, None
    root = Path(top.strip())
    if (
        _run_git(["ls-files", "--error-unmatch", "--", "__init__.py"], source_dir)
        is None
    ):
        return None, None
    sha = (_run_git(["rev-parse", "HEAD"], root) or "").strip()
    if len(sha) != 40:
        return None, None
    status = _run_git(["status", "--porcelain", "--", *_DIRTY_PATHSPEC], root)
    return sha, (None if status is None else bool(status.strip()))


#: The two parts of an export that later stages read, as its report says them
#: apart: bio2tiff's ``details`` flag to the report's time field.
#: The frames are everything in ``Tiff/`` but the clock, ``Tiff/_frame_times.json``.
EXPORT_PART_TIMES = {
    "frames_changed": "frames_changed_at",
    "clock_changed": "clock_changed_at",
}


def write_stage_checkpoint(
    config: Mapping[str, Any],
    stage: str,
    checkpoint: str,
    *,
    message: str = "",
    return_code: int | None = None,
    details: Mapping[str, Any] | None = None,
    ran_at: str | None = None,
    outputs_changed_at: str | None = None,
    export_part_times: Mapping[str, str] | None = None,
    process: Mapping[str, Any] | None = None,
) -> Path | None:
    """Write one stage report atomically; a write error is logged, never raised.

    Args:
        config: The experiment config; the report goes under its
            ``source_directory`` (a shard when this process has a run scope).
            ``None`` comes back when it is unset.
        stage: The stage name the report file is named after.
        checkpoint: The label ``status`` reads (``started``, ``verified``,
            ``partial``, ``failed``).
        message: The stage's one-line outcome.
        return_code: ``None`` for a start record, else the stage's exit code.
        details: The stage's details; ``outputs_changed: False`` carries the
            previous report's ``outputs_changed_at`` forward.
        ran_at: When the stage last ran over these outputs; default now. A
            ``verify`` passes the run's time.
        outputs_changed_at: When the outputs last changed, overriding the
            ``outputs_changed`` rule; ``verify`` passes the run's value.
        export_part_times: ``bio2tiff`` only: the run's ``frames_changed_at`` and
            ``clock_changed_at``, passed by ``verify``; default from the details.
        process: The ``process`` block to record instead of this process's own, as
            ``verify`` passes the producing run's. An empty mapping
            records none.
    """
    path = stage_report_path(config, stage)
    if path is None:
        return None

    now = utc_now_iso()
    payload = {
        "schema_version": 1,
        "stage": stage,
        "checkpoint": checkpoint,
        "return_code": return_code,
        "message": message,
        "details": _jsonable(details or {}),
        "updated_at": now,
        # When the stage last RAN over the outputs this report describes: what
        # its OWN staleness is judged on (`stale_downstream`). `updated_at` is
        # when the report was written; a `verify` writes one and runs nothing,
        # so it passes the run's time here. REPORTING ONLY ([INV-21]).
        "ran_at": ran_at or now,
    }
    if process is None:
        payload["process"] = _process_identity()
    elif process:
        payload["process"] = _jsonable(process)
    # When this stage's OUTPUTS last changed — what a downstream report is stale
    # against (`stale_downstream`), as opposed to when the stage last RAN. A run that
    # resumed every job (`details["outputs_changed"] is False`) and a start
    # checkpoint (rc None) carry the previous report's value forward; a re-run that
    # changed nothing used to mark every consumer "previous generation".
    # REPORTING ONLY: no runner reads it ([INV-21]).
    changed = (details or {}).get("outputs_changed")
    changed_at = outputs_changed_at or (
        _previous_outputs_changed_at(path)
        if return_code is None or changed is False
        else now
    )
    if changed_at:
        payload["outputs_changed_at"] = changed_at
    if stage == "bio2tiff":
        payload.update(
            _export_part_times(path, details or {}, return_code, now)
            if export_part_times is None
            else export_part_times
        )
    # A partial record SAYS it is partial. Without this, {"return_code": 0,
    # "message": "1 position(s) OK"} reads exactly like a whole-experiment run
    # that happened to process one position — the reader has no way to tell, and
    # that indistinguishability is the defect, not the sharding.
    scope = current_run_scope()
    if scope is not None:
        payload["scope"] = scope
        earlier = _earlier_array_tasks(path, scope)
        if earlier:
            payload[EARLIER_ARRAY_TASKS] = earlier
    try:
        save_json_atomic(path, payload)
    except Exception as exc:  # noqa: BLE001 - besteffort
        # Checkpoints are advisory — never fail the stage on a write error — but
        # don't vanish a disk-full / permission problem entirely.
        logger.debug("Could not write checkpoint %s: %s", path, exc)
        return None
    return path


def _previous_outputs_changed_at(path: Path) -> str | None:
    """The outputs-changed time the last report at ``path`` carried
    (`_recorded_change_time`), or None with no readable report or none known."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, Mapping):
        return None
    if data.get("return_code") is None:
        # A start record carries a time forward and makes none: its own
        # ``updated_at`` is when the run began, not when outputs changed. Read
        # as one, the export refused through `run_stage` after it was dated at
        # its start. `_recorded_change_time` keeps the fallback
        # for a status reader, for whom a killed run may have written.
        return str(data.get("outputs_changed_at") or "") or None
    return _recorded_change_time(data) or None


def _export_part_times(
    path: Path, details: Mapping[str, Any], return_code: int | None, now: str
) -> dict[str, str]:
    """When each part of an export last changed (`EXPORT_PART_TIMES`), for the
    record about to replace the one at ``path``; a part not known is left out, and
    a reader takes ``outputs_changed_at`` for it (`_recorded_part_time`).

    A start record, and a run that changed nothing, carry both times forward; a
    run that changed one part dates that one now and carries the other. A finished
    report from before the parts were recorded gives its one time for both. A run
    that never finished may have written either part, so a start record over one
    carries neither: the next export's other part is then dated with its outputs.
    """
    previous = _read_report(path)
    carried: dict[str, str] = {}
    if previous is not None:
        finished = previous.get("return_code") is not None
        for field in EXPORT_PART_TIMES.values():
            if finished:
                carried[field] = _recorded_part_time(previous, field)
            elif return_code is not None:
                # The start record of the run now reporting its result.
                carried[field] = str(previous.get(field) or "")
    if return_code is None or details.get("outputs_changed") is False:
        times = carried
    else:
        times = {
            field: now if details[flag] else carried.get(field, "")
            for flag, field in EXPORT_PART_TIMES.items()
            if flag in details
        }
    return {field: when for field, when in times.items() if when}


def _recorded_part_time(data: Mapping[str, Any], field: str) -> str:
    """When a report says one part of its stage's outputs last changed: ``field``
    (a value of `EXPORT_PART_TIMES`), else the time of its last change of any kind
    (`_recorded_change_time`), which no part's change is later than."""
    return str(data.get(field) or "") or _recorded_change_time(data)


def _recorded_change_time(data: Mapping[str, Any]) -> str:
    """When a report says its stage's outputs last changed.

    Its ``outputs_changed_at``; else "" (not known) for a run refused before it
    wrote (`REFUSED_BEFORE_WRITING`, carried by the verifications after it), with
    nothing on record before it: nothing on record made the outputs (an export
    refused over TIFFs placed by hand); else its ``updated_at``, for
    a report from before the field existed or a run with nothing on record
    before it (assume it changed: the conservative reading).
    """
    value = data.get("outputs_changed_at")
    if value:
        return str(value)
    details = data.get("details")
    if isinstance(details, Mapping) and details.get(REFUSED_BEFORE_WRITING) is True:
        return ""
    return str(data.get("updated_at") or "")


#: The ``details`` key a run sets when it was refused before it wrote, removed
#: or moved anything (an export with no raw file; bio2tiff's ``_refused``). Its
#: readers read what was there before it, so `suspect_downstream` does not name
#: them. Its own key: ``outputs_changed: False`` alone is also what
#: a failed run that resumed every other job says (tracking with one position's
#: masks missing), whose readers stay named.
REFUSED_BEFORE_WRITING = "refused_before_writing"


def _run_wrote_nothing(details: Any) -> bool:
    """Whether a FAILED record is a run's own refusal before it wrote anything
    (`REFUSED_BEFORE_WRITING`). A verification's record (``verification``) never
    is: its failure says the outputs are not what the run left.
    """
    return (
        isinstance(details, Mapping)
        and details.get(REFUSED_BEFORE_WRITING) is True
        and "verification" not in details
    )


def refused_before_writing_details(
    config: Mapping[str, Any], stage: str
) -> dict[str, Any]:
    """The details of a run refused before it wrote, removed or moved anything.

    They say so (`REFUSED_BEFORE_WRITING`, ``outputs_changed: False``) only when
    the report they replace hides nothing: none at all, a run that finished, or
    another such refusal. Over a run that never finished or one that
    failed, its outputs may be what that run left half-written, so the details
    are empty and its readers stay named, as they were before the refusal; so
    too under a run scope (``--positions``), whose shard is not the whole report.

    Args:
        config: The experiment config; its stage report is read, not written.
        stage: The stage name the report file is named after.
    """
    marker: dict[str, Any] = {"outputs_changed": False, REFUSED_BEFORE_WRITING: True}
    if current_run_scope() is not None:
        # A shard says nothing of the whole-stage report it sits beside.
        return {}
    path = existing_stage_report_path(config, stage)
    if path is None or not path.is_file():
        return marker
    previous = _previous_whole_report(config, stage)
    if previous is None:
        # Unreadable, or a part of the stage re-ran after it: not known.
        return {}
    if previous.get("return_code") == 0 or (
        previous.get("return_code") is not None
        and _run_wrote_nothing(previous.get("details"))
    ):
        return marker
    return {}


def write_stage_result(
    config: Mapping[str, Any],
    result: StageResult,
    *,
    checkpoint: str | None = None,
) -> Path | None:
    """Record how a stage ended, for `friendchip status`.

    A run that succeeded while its own check found outputs missing is recorded as
    partial.

    Args:
        config: The experiment config.
        result: What the stage returned.
        checkpoint: The word to record; ``None`` works it out from the result.

    Returns:
        The report file, or ``None`` with no source directory.
    """
    # A runner that self-verifies puts the verifier's dict in details["verification"].
    # rc alone would label a run "verified" while that dict says ok=false (e.g. a
    # position silently skipped: the runner's failure counter never saw it, but the
    # verifier finds its output missing). Report that honestly as "partial" — rc is
    # left alone, so best-effort stages keep exiting 0 and `reanalyse` keeps going.
    resolved_checkpoint = checkpoint or _checkpoint_label(result)
    return write_stage_checkpoint(
        config,
        result.stage,
        resolved_checkpoint,
        message=result.message,
        return_code=result.return_code,
        details=result.details,
    )


#: The ``details`` key a verification writes beside its own when the run it
#: keeps from succeeded and recorded no details at all, so the
#: record is never read as one whose run's details a failed verify dropped (for
#: the declaration stages such a run is a skip from before skips said so). A
#: later verify carries it; a re-run writes its own details.
RUN_RECORDED_NO_DETAILS = "run_recorded_no_details"


def write_verification_result(
    config: Mapping[str, Any], result: StageResult
) -> Path | None:
    """Write what ``friendchip verify`` found, keeping what the run recorded.

    A verification rebuilds no output. Its report has its own verdict and
    ``updated_at``, and keeps the rest of the whole-stage report:

    - after a run that succeeded: ``ran_at``, ``outputs_changed_at`` (with an export's
      part times), the ``process`` block and every detail. A run that recorded no
      details is marked ``RUN_RECORDED_NO_DETAILS``;
    - after a run that failed: ``ran_at``, ``outputs_changed_at`` and ``process``, not
      the details. A failed verification of a skip keeps them too;
    - after a run that never finished (``return_code: null``): ``ran_at`` and
      ``process``. ``outputs_changed_at`` is dated now: nothing records when the
      killed run wrote.

    A missing ``process`` block stays absent.

    With no readable whole-stage report, or with a newer or unreadable ``--positions``
    report, the verification is a fresh record dated now. Its ``process`` block is the
    one every report agrees on (``_agreed_producer``), else absent.

    Args:
        config: The experiment config; the report is read from and written under
            its ``source_directory`` (from the legacy location when only that one
            exists).
        result: The verification's result; its ``details`` hold only
            ``verification``.
    """
    previous = _previous_whole_report(config, result.stage)
    if previous is None:
        return write_stage_checkpoint(
            config,
            result.stage,
            _checkpoint_label(result),
            message=result.message,
            return_code=result.return_code,
            details=result.details,
            # {} when no one producer is on record: written as no block at all.
            process=_agreed_producer(config, result.stage),
        )
    block = previous.get("process")
    # {} = "the run's report names no producer": written as no block at all.
    process = block if isinstance(block, Mapping) else {}
    run_time = str(previous.get("ran_at") or previous.get("updated_at") or "")
    changed_at = _recorded_change_time(previous)
    part_times = {
        field: str(previous[field])
        for field in EXPORT_PART_TIMES.values()
        if previous.get(field)
    }
    details = dict(result.details)
    if previous.get("return_code") is None:
        # The start record's values predate the run that was killed.
        changed_at, part_times = "", {}
    elif (
        previous["return_code"] != 0
        and isinstance(previous.get("details"), Mapping)
        and previous["details"].get(REFUSED_BEFORE_WRITING) is True
    ):
        # A run refused before it wrote, or a verification of one (which
        # changes nothing either): the outputs are what was there before it,
        # changed when the record says or at no time it knows.
        details["outputs_changed"] = False
        details[REFUSED_BEFORE_WRITING] = True
    elif previous["return_code"] == 0:
        carried = previous.get("details")
        details = dict(carried) if isinstance(carried, Mapping) else {}
        if not details:
            # Left as it is, the record would hold the verification alone,
            # which is what a run whose details a failed verify dropped looks
            # like (`declaration_status`'s ``details_lost``).
            details[RUN_RECORDED_NO_DETAILS] = True
        details.update(result.details)
    elif _is_verified_skip(previous.get("details")):
        details = {**previous["details"], **result.details}
    return write_stage_checkpoint(
        config,
        result.stage,
        _checkpoint_label(result),
        message=result.message,
        return_code=result.return_code,
        details=details,
        ran_at=run_time or None,
        outputs_changed_at=changed_at or None,
        export_part_times=part_times,
        process=process,
    )


def _is_verified_skip(details: Any) -> bool:
    """Whether a failed record's *details* are a verification's over a skipped run.

    A run that skips returns 0 and records ``skipped`` as True or as its reason,
    so only a verification can have failed over one. A list under that key is no
    skip: it names the jobs a run passed over beside those it ran (optical_flow).
    """
    if not isinstance(details, Mapping) or "verification" not in details:
        return False
    skipped = details.get("skipped")
    return skipped is True or (isinstance(skipped, str) and bool(skipped))


def _previous_whole_report(
    config: Mapping[str, Any], stage: str
) -> dict[str, Any] | None:
    """The stage's whole-stage report when no shard was written after it, else None."""
    path = (
        existing_stage_report_path(config, stage)
        if current_run_scope() is None
        else stage_report_path(config, stage)
    )
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    # A per-position shard written after this report re-ran part of the stage:
    # no single report describes every output, and the verification's new whole
    # report would supersede the shard (`_aggregate_row`), so carrying this
    # report's older times would hide the re-run from its consumers.
    written = str(data.get("updated_at") or "")
    root = report_directory(config)
    for shard in sorted(root.glob(f"{stage}.scope-*.json")) if root else ():
        try:
            other = json.loads(shard.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if (
            not isinstance(other, Mapping)
            or str(other.get("updated_at") or "") > written
        ):
            return None
    return data


#: What a ``process`` block must agree on, across every report on record, for a
#: verify with no whole-stage report to name a producer: the machine, the
#: checkout and the commit (user decision).
_PRODUCER_KEYS = ("host", "manifest", "commit")


def _read_report(path: Path) -> dict[str, Any] | None:
    """One report as a mapping, or None when it cannot be read as one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _reports_on_record(
    config: Mapping[str, Any], stage: str
) -> list[dict[str, Any]] | None:
    """The reports ``status`` folds into *stage*'s row, or None when one of them
    cannot be read.

    The whole-stage report when there is one, with every shard written after it
    (all shards when there is none), less the ``--positions`` shards a complete
    array replaced (``_shards_on_record``). The whole-stage report is left out
    when those shards speak for every requested position, as
    `_aggregate_row` leaves it out: no output it describes is left.
    Shared by the verify's producer (`_agreed_producer`), the warehouse's
    (`producing_checkout`) and the declaration check (`declaration_status`), so
    none reads only the whole-stage report.
    """
    root = report_directory(config)
    if root is None:
        return []
    whole_record: dict[str, Any] | None = None
    cutoff: str | None = None
    whole = existing_stage_report_path(config, stage)
    if whole is not None and whole.is_file():
        whole_record = _read_report(whole)
        if whole_record is None:
            return None
        cutoff = str(whole_record.get("updated_at") or "")
    shards: list[Mapping[str, Any]] = []
    for path in sorted(root.glob(f"{stage}.scope-*.json")):
        data = _read_report(path)
        if data is None:
            return None
        # The same supersession rule as `_aggregate_row`: a shard older than the
        # whole report describes outputs the whole run made again.
        if cutoff is None or str(data.get("updated_at") or "") > cutoff:
            shards.append(data)
    # ...less those a later complete array replaced.
    requested = _requested_positions(config)
    kept = [dict(d) for d in _shards_on_record(shards, requested)]
    covered = {pos for data in kept for pos in _shard_positions(data, requested)}
    if whole_record is None or (requested and set(requested) <= covered):
        return kept
    return [whole_record, *kept]


def _agreed_producer(config: Mapping[str, Any], stage: str) -> dict[str, Any]:
    """The ``process`` block every report on record for *stage* agrees on, else {}.

    For a verify with no whole-stage report to keep from. The reports
    on record are the ones ``status`` folds into the stage's row
    (`_reports_on_record`). When every one of them carries a
    block and all agree on ``_PRODUCER_KEYS``, the result is the keys whose value is the same in every
    block, so no one shard's ``pid`` or ``dirty`` flag is asserted for the rest.
    Anything else is {}: no report or shard at all, an unreadable one (its writer
    is unknown), one without a block, or two that disagree.
    """
    records = _reports_on_record(config, stage)
    if records is None:
        return {}
    blocks: list[Mapping[str, Any]] = []
    for record in records:
        block = record.get("process")
        if not isinstance(block, Mapping):
            return {}
        blocks.append(block)
    if not blocks:
        return {}
    first = blocks[0]
    if any(b.get(k) != first.get(k) for b in blocks for k in _PRODUCER_KEYS):
        return {}
    return {
        key: value
        for key, value in first.items()
        if all(key in b and b[key] == value for b in blocks)
    }


def _checkpoint_label(result: StageResult) -> str:
    if result.return_code != 0:
        return "failed"
    verification = result.details.get("verification")
    if isinstance(verification, Mapping) and not (
        verification.get("ok") or verification.get("complete", False)
    ):
        return "partial"
    return "verified"


# ---------------------------------------------------------------------------
# Reading the reports back — `friendchip status`
#
# [INV-21] keeps this one-way: reports are a REPORTING artifact and no runner may
# read them to decide work (a record co-located with nothing will outlive its
# outputs and lie). Everything below is for a human or a script, never for resume.
# ---------------------------------------------------------------------------

# What a stage's report says happened, in the order a reader cares about.
STATUS_NEVER_FINISHED = "never finished"
STATUS_FAILED = "failed"
STATUS_PARTIAL = "partial"
STATUS_OK = "ok"
STATUS_MISSING = "not run"
#: `return_code: null` and the writing process is still alive. NOT a problem —
#: this is what a healthy stage looks like while you watch it.
STATUS_RUNNING = "running"
#: `return_code: null` and liveness could not be checked from here — the report
#: was written on another host (SLURM), or psutil is unavailable. Neither reading
#: is asserted; the summary names both.
STATUS_UNKNOWN = "unknown"

#: How bad each status is, for folding many shards into one row. Ordering, not
#: identity: the aggregate takes the WORST shard, because a stage is only as
#: healthy as its unhealthiest task and the pessimistic reading is the safe one
#: for a check whose whole job is to surface a silent kill.
_WORSE = {
    STATUS_OK: 0,
    STATUS_RUNNING: 1,
    STATUS_MISSING: 2,
    STATUS_UNKNOWN: 3,
    STATUS_PARTIAL: 4,
    STATUS_NEVER_FINISHED: 5,
    STATUS_FAILED: 6,
}


def _collect_reports(
    config: Mapping[str, Any], stage: str | None = None
) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Every readable report as ``(whole-stage reports, shards)`` keyed by stage.

    The one reading of the report directories, shared by `read_stage_reports`
    and `stage_status` so the two fold the same reports. With
    *stage* only that stage's files are read. An unreadable report is warned
    about and left out.
    """
    whole: dict[str, dict[str, Any]] = {}
    shards: dict[str, list[dict[str, Any]]] = {}
    patterns = (
        ("*.json",) if stage is None else (f"{stage}.json", f"{stage}.scope-*.json")
    )

    def _scan(directory: Path | None, *, legacy: bool) -> None:
        if directory is None or not directory.is_dir():
            return
        for path in sorted(
            {p for pattern in patterns for p in directory.glob(pattern)}
        ):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                logger.warning("Unreadable stage report %s: %s", path, exc)
                continue
            if not isinstance(data, Mapping):
                continue
            # The stage name comes from the PAYLOAD, so a shard filename
            # (`segmentation.scope-Pos03.json`) does not become a stage called
            # "segmentation.scope-Pos03"; `path.stem` is only the fallback for a
            # pre-scope report, which is never sharded.
            name = str(data.get("stage") or path.stem)
            if legacy and (name in whole or name in shards):
                # Same precedence as `existing_stage_report_path`: the current
                # location wins ENTIRELY for a stage that has a report there.
                continue
            if "scope" in data or ".scope-" in path.name:
                shards.setdefault(name, []).append(dict(data))
            else:
                whole[name] = dict(data)

    _scan(report_directory(config), legacy=False)
    # `existing_stage_report_path` has always fallen back to the pre-R4
    # `.friendchip/checkpoints/` location, and `stage_status` therefore saw a
    # legacy-only experiment correctly — but the BULK reader, which `friendchip
    # status` and `reanalyse`'s post-flight use, scanned only the new directory.
    # So an experiment processed before the rename read as never run, and a mixed
    # tree silently lost its legacy-only stages. Nothing is migrated:
    # a report is regenerated by the next run anyway.
    _scan(legacy_report_directory(config), legacy=True)
    return whole, shards


def read_stage_reports(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every stage report for this experiment, newest field set intact.

    Stages are returned in pipeline order, with stages that have no report at all
    included as ``not run`` — absence is a fact a reader needs, and a table that
    silently omitted them would be the same "report only the survivors" mistake
    the runner rules warn about.

    A stage the config switches off (the optical-flow stages unless enabled) has
    no row, neither its ``not run`` nor the report of a run that did nothing.

    Args:
        config: The experiment config; its ``source_directory`` is read, to
            find ``.friendchip/reports/`` (and the legacy
            ``.friendchip/checkpoints/``), and the optical-flow switches.
            Nothing is written.
    """
    from friendchip.config.store import PIPELINE_STAGE_ORDER

    ordered = [stage for _env, stage in PIPELINE_STAGE_ORDER]
    whole, shards = _collect_reports(config)

    # Lazy: the registry imports this module.
    from friendchip.stages.registry import SWITCHED_STAGES, stage_switched_off

    rows: list[dict[str, Any]] = []
    known = set(whole) | set(shards)
    for stage in ordered + [s for s in sorted(known) if s not in ordered]:
        row = _aggregate_row(config, stage, whole.get(stage), shards.get(stage, []))
        # A stage the config switches off has no row: a run of it did nothing,
        # and optical flow off (the default) is not something to report on every
        # experiment (user, 2026-11-23). Switched on since its
        # last run did nothing, it has not run.
        if stage in SWITCHED_STAGES and (
            row.get("disabled") or row["status"] == STATUS_MISSING
        ):
            if stage_switched_off(config, stage):
                continue
            if row.get("disabled"):
                row = _status_row(stage, None)
        rows.append(row)
    return rows


def _requested_positions(config: Mapping[str, Any]) -> list[str]:
    """The positions the STAGE was asked for, or [] when the config does not say.

    The denominator for "how much of this stage actually reported". Empty means
    unknown — an unset ``positions.selected`` means *all discovered positions*,
    which cannot be resolved from the config alone, and inventing a denominator
    would turn "cannot tell" into a false all-clear.
    """
    section = config.get("positions")
    if not isinstance(section, Mapping):
        return []
    selected = section.get("selected")
    if not isinstance(selected, (list, tuple)):
        return []
    return name_list(selected)


def _size_int(value: Any) -> int | None:
    """A recorded array-size value, or None unless it is a real integer."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _array_size(scope: Mapping[str, Any]) -> tuple[Any, ...] | None:
    """A task-keyed shard's recorded array size as ``(job, count, min, max, step)``.

    None for a shard from before the size was recorded, and for one whose size
    cannot be read: either way the shard keeps the reading it always had.
    """
    if "array_task_count" not in scope:
        return None
    values: dict[str, int | None] = {}
    for key, _env in _ARRAY_SIZE_ENV:
        if key in scope:
            value = _size_int(scope[key])
            if value is None:
                return None
            values[key] = value
        else:
            values[key] = None
    count = values["array_task_count"]
    first, last, step = (
        values["array_task_min"],
        values["array_task_max"],
        values["array_task_step"],
    )
    if count is None or count < 1 or (step is not None and step < 1):
        return None
    if first is not None and last is not None and first > last:
        return None
    return (values["array_job_id"], count, first, last, step)


def _named_positions(data: Mapping[str, Any]) -> list[str]:
    """The positions a shard's ``--positions`` scope names, [] for a task-keyed one."""
    scope = data.get("scope")
    if not isinstance(scope, Mapping):
        return []
    return [str(p) for p in scope.get("positions") or ()]


def _array_ids(size: tuple[Any, ...]) -> set[int] | None:
    """The task ids an array's recorded size enumerates, or None for an irregular
    list (``--array=1,3,7``), whose bounds and step do not give its count."""
    _job, count, first, last, step = size
    if first is None or last is None:
        return None
    ids = range(first, last + 1, step or 1)
    return set(ids) if len(ids) == count else None


class _ReportTime(NamedTuple):
    """When a report's process started (None when not recorded), and when the
    report was written."""

    started: float | None
    written: str


def _report_time(started: Any, written: Any) -> _ReportTime:
    """The two times of one report, each checked for its type."""
    known = isinstance(started, (int, float)) and not isinstance(started, bool)
    return _ReportTime(float(started) if known else None, str(written or ""))


def _shard_time(data: Mapping[str, Any]) -> _ReportTime:
    """A shard's own times."""
    proc = data.get("process")
    started = proc.get("started_at") if isinstance(proc, Mapping) else None
    return _report_time(started, data.get("updated_at"))


def _later_than_array(report: _ReportTime, array: Sequence[_ReportTime]) -> bool:
    """Did *report*'s run begin after the array whose reports are *array* began?

    Process starts are compared when every report has one: a repair can finish
    before a long task of the array it repairs. Else the times written are. A tie,
    or a report with no time, is not later, so the caller keeps its warning.
    """
    starts = [t.started for t in array if t.started is not None]
    if report.started is not None and len(starts) == len(array):
        return report.started > min(starts)
    return report.written > min(t.written for t in array)


class _ArrayReports:
    """What the shards on disk say of one array: its tasks, whether every one of
    them reads ``ok``, its times and its positions."""

    def __init__(self) -> None:
        self.tasks: set[int] = set()
        self.all_ok = True
        self.times: list[_ReportTime] = []
        self.positions: set[str] = set()


def _arrays_on_disk(
    shards: Sequence[Mapping[str, Any]], since: str
) -> dict[tuple[bool, tuple[Any, ...]], _ArrayReports]:
    """Every array the shards record, keyed by (ran with ``--positions``, size).

    A task counts for its array from its own shard, and from the shard that
    replaced it (``EARLIER_ARRAY_TASKS``). Reports written up to *since*, the
    whole-stage report's time, are left out: that run replaced them.
    """
    arrays: dict[tuple[bool, tuple[Any, ...]], _ArrayReports] = {}
    for data in shards:
        positions = _named_positions(data)
        scope = data.get("scope")
        records: list[tuple[Mapping[str, Any], Mapping[str, Any], _ReportTime]] = []
        if isinstance(scope, Mapping):
            records.append((scope, data, _shard_time(data)))
        earlier = data.get(EARLIER_ARRAY_TASKS)
        for entry in earlier if isinstance(earlier, list) else ():
            if isinstance(entry, Mapping):
                when = _report_time(entry.get("started_at"), entry.get("updated_at"))
                records.append((entry, entry, when))
        for ran, report, when in records:
            task = _size_int(ran.get("array_task_id"))
            size = _array_size(ran)
            if task is None or size is None or (since and when.written <= since):
                continue
            if positions and size[0] is None:
                # Without a job id two arrays of `--positions` look like one.
                continue
            array = arrays.setdefault((bool(positions), size), _ArrayReports())
            array.tasks.add(task)
            if _status_row("", dict(report))["status"] != STATUS_OK:
                array.all_ok = False
            array.times.append(when)
            array.positions.update(positions)
    return arrays


class _SilentTasks(NamedTuple):
    """The array tasks that never wrote a report (``_silent_array_tasks``)."""

    named: list[int]
    unnamed: int
    #: The size of the arrays the unnamed are counted in.
    unnamed_of: int
    #: Selected positions whose report is older than a `--positions` array that
    #: lost a task: the lost task may have been theirs.
    older_positions: list[str]


def _silent_array_tasks(
    shards: Sequence[Mapping[str, Any]],
    requested: Sequence[str],
    silent: Sequence[str],
    since: str,
) -> _SilentTasks:
    """The array tasks that never wrote a report, from the recorded array sizes.

    Ids are named when the bounds and step enumerate exactly the recorded count; an
    irregular ``--array=1,3,7`` cannot be enumerated, and its shortfall is counted.

    A report left by an older run does not stand for a lost task:

    - Task-keyed array: task N counts as reported when the ``scope-task<N>`` shard is
      this array's, or began later (the task submitted again as its own array).
    - ``--positions`` array: a lost task's positions are not known. It is not named
      when every selected position has a report from this array or a later run, or has
      no report at all (*silent*, which the row names itself). With no selection
      nothing says which positions the task had: it is named until a later run with
      no ``--positions``.

    Args:
        shards: The stage's shards, those a complete array replaced included.
        requested: The selected positions, [] when the config names none.
        silent: The selected positions with no report at all.
        since: When the whole-stage report was written, "" without one.
    """
    by_task: dict[int, _ReportTime] = {}
    for data in shards:
        scope = data.get("scope")
        if isinstance(scope, Mapping) and not _named_positions(data):
            task = _size_int(scope.get("array_task_id"))
            if task is not None:
                by_task[task] = _shard_time(data)

    named: set[int] = set()
    older: set[str] = set()
    unnamed = unnamed_of = 0
    for (by_position, size), array in _arrays_on_disk(shards, since).items():
        ids = _array_ids(size)
        enumerable = ids is not None and array.tasks <= ids
        lost = ids - array.tasks if ids is not None and enumerable else set()
        missing = len(lost) if enumerable else max(0, size[1] - len(array.tasks))
        if not missing:
            continue
        if by_position:
            later = [
                data
                for data in shards
                if _later_than_array(_shard_time(data), array.times)
            ]
            if not all(_named_positions(data) for data in later):
                continue  # a later task-keyed run went over every position
            fresh = array.positions.union(silent, *map(_named_positions, later))
            left = [p for p in requested if p not in fresh]
            if requested and not left:
                continue
            older.update(left)
        else:
            lost = {
                t
                for t in lost
                if t not in by_task or not _later_than_array(by_task[t], array.times)
            }
        if enumerable:
            named |= lost
        else:
            unnamed += missing
            unnamed_of += size[1]
    return _SilentTasks(sorted(named), unnamed, unnamed_of, sorted(older))


def _complete_arrays(
    shards: Sequence[Mapping[str, Any]],
) -> list[tuple[str, set[str]]]:
    """Every complete array as ``(when it began reporting, the positions its
    ``--positions`` named)``; no positions for a task-keyed array, which ran the
    stage over the whole selection.

    Once complete, an array replaces the older ``--positions`` shards it covers, as a
    whole-stage report does.

    An array is one recorded size with its job id. It is complete when every task id has
    a report and every report reads ``ok``. An irregular ``--array`` list needs as many
    reports as its count. A report written over since counts as it read then: a failed
    task submitted again as its own array completes that one-task array and not the
    first. A shard without a recorded size completes nothing.

    The time is the array's earliest report. A shard written between two of its reports
    is therefore kept.
    """
    complete: list[tuple[str, set[str]]] = []
    for (_by_position, size), array in _arrays_on_disk(shards, "").items():
        ids = _array_ids(size)
        whole = array.tasks == ids if ids is not None else len(array.tasks) == size[1]
        began = min(t.written for t in array.times)
        if size[0] is not None and whole and array.all_ok and began:
            complete.append((began, array.positions))
    return complete


def _shards_on_record(
    shards: Sequence[Mapping[str, Any]],
    requested: Sequence[str],
) -> list[Mapping[str, Any]]:
    """*shards* without the ``--positions`` shards complete arrays replaced.

    See ``_complete_arrays``. A position shard is dropped only when every
    position it names was run again by a complete array whose earliest report is
    strictly later than the shard. A task-keyed array ran ``positions.selected``, or
    every position with no selection; ``--positions`` can name one outside it. An
    array with ``--positions`` ran the positions its own shards name.
    Task-keyed shards are never dropped.
    """
    wanted = set(requested)
    selection = ""
    by_position: dict[str, str] = {}
    for when, covered in _complete_arrays(shards):
        if not covered:
            selection = max(selection, when)
        for pos in covered:
            by_position[pos] = max(by_position.get(pos, ""), when)

    def _run_again_at(pos: str) -> str:
        """When the latest complete array that ran *pos* began reporting, or ""."""
        whole = selection if not wanted or pos in wanted else ""
        return max(whole, by_position.get(pos, ""))

    kept: list[Mapping[str, Any]] = []
    for data in shards:
        positions = _named_positions(data)
        written = str(data.get("updated_at") or "")
        if positions and all(written < _run_again_at(pos) for pos in positions):
            continue
        kept.append(data)
    return kept


def _shard_positions(data: Mapping[str, Any], requested: Sequence[str]) -> list[str]:
    """The positions one shard speaks for: those its ``--positions`` scope names,
    else, for an array task, every requested position; with no selection, a
    ``task N`` (or ``?``) key of its own."""
    scope = data.get("scope")
    positions = _named_positions(data)
    if positions:
        return positions
    task = scope.get("array_task_id") if isinstance(scope, Mapping) else None
    if task is not None and requested:
        # An array task that names no positions was not narrowed (only
        # `--positions` declares a scope), so it ran the stage over the whole
        # selection and speaks for every requested position. Read as "task N" it
        # matched none of them, and a run whose every task succeeded was partial
        # with all of them silent.
        return list(requested)
    # No selection to stand for: it still reported SOMETHING; key it by task so
    # two such shards do not collapse into one.
    return [f"task {task}"] if task is not None else ["?"]


def _aggregate_row(
    config: Mapping[str, Any],
    stage: str,
    whole: dict[str, Any] | None,
    shards: list[dict[str, Any]],
) -> dict[str, Any]:
    """One row for *stage*, folding every partial-scope shard into it.

    An unsharded experiment takes the first branch and renders exactly as before.

    The counting rule is the runner rule, applied to reports: ``n_ok`` counts
    SUCCESSES PER POSITION, never ``total - len(failures)``. A task the OOM
    killer stopped leaves an rc=null shard, and a task that never started leaves
    no shard at all — the second is invisible to any count derived by
    subtraction, and it is the one worth catching.
    """
    whole_row = _status_row(stage, whole) if whole is not None else None
    cutoff = ""
    if whole_row is not None:
        # A whole-stage run SUPERSEDES every shard written before it: the stage was
        # run again over all of its positions, so an older shard is a record of a
        # run the newer one replaced. Without this a `--positions Pos01` shard
        # defined coverage forever — Pos01 covered, nineteen positions "silent",
        # the row PARTIAL — while the stage's own later full report, rc=0 and
        # verified, was never consulted. A shard NEWER than the whole
        # report is a re-run of that position after the full pass and still counts.
        cutoff = whole_row["updated_at"] or ""
        shards = [d for d in shards if str(d.get("updated_at") or "") > cutoff]
    requested = _requested_positions(config)
    # A complete array supersedes the older `--positions` shards it covers the
    # same way. What it replaced may still show that another array lost
    # a task, so the lost tasks are read from every shard.
    all_shards = shards
    shards = [dict(d) for d in _shards_on_record(shards, requested)]
    if not shards:
        return _status_row(stage, whole)

    shard_rows = [_status_row(stage, data) for data in shards]
    per_shard = list(shard_rows)
    covered: dict[str, str] = {}
    for data, row in zip(shards, shard_rows, strict=True):
        for pos in _shard_positions(data, requested):
            # Worst outcome wins per position: a position re-run after a failure
            # is the caller's business, and the pessimistic reading is the safe
            # one for a check whose job is to surface a silent kill.
            if pos not in covered or _WORSE[row["status"]] > _WORSE[covered[pos]]:
                covered[pos] = row["status"]

    if whole_row is not None:
        # The older whole-stage run is the baseline for every requested position
        # no newer shard re-ran; a position it covered is not "silent".
        baseline_positions = [p for p in requested if p not in covered]
        for pos in baseline_positions:
            covered[pos] = whole_row["status"]
        # ...and ONLY for those. It used to be appended unconditionally, so a
        # whole-stage FAILURE that every requested position has since been
        # repaired past — a newer successful shard for each — still won
        # `max(per_shard, _WORSE)`: the row read "2/2 position(s) OK" beside
        # status `failed` and the old rc=1, and `status` and the post-flight both
        # reported the stale failure. With no requested positions at
        # all the coverage is UNKNOWN, and the conservative reading is kept.
        if baseline_positions or not requested:
            per_shard.append(whole_row)
    ok_positions = sorted(p for p, s in covered.items() if s == STATUS_OK)
    bad_positions = sorted(p for p, s in covered.items() if s != STATUS_OK)
    silent = sorted(p for p in requested if p not in covered)
    # A lost array task can leave no position silent: a task-keyed one names no
    # positions, and an older report can stand where the lost one should. The
    # array's recorded size names the task instead.
    lost = _silent_array_tasks(all_shards, requested, silent, cutoff)
    unfinished_elsewhere = (
        _unfinished_elsewhere(whole_row, shard_rows) if whole_row is not None else []
    )

    worst = max(per_shard, key=lambda r: _WORSE[r["status"]])
    status = worst["status"]
    if status == STATUS_OK and (silent or lost.named or lost.unnamed):
        # Every shard that spoke says OK, and a requested position (or an array
        # task) produced no report at all. That is precisely the OOM-killed task
        # this command exists to surface, and it is NOT an ok stage.
        status = STATUS_PARTIAL

    newest = max(per_shard, key=lambda r: r["updated_at"] or "")
    n_total = len(requested) if requested else len(covered)
    hosts = sorted({r["host"] for r in per_shard if r["host"]})
    parts = [f"{len(ok_positions)}/{n_total} position(s) OK"]
    if bad_positions:
        parts.append(f"{len(bad_positions)} not OK: {', '.join(bad_positions[:6])}")
    if silent:
        parts.append(f"{len(silent)} produced NO report: {', '.join(silent[:6])}")
    if lost.named:
        named = ", ".join(f"task {t}" for t in lost.named[:6])
        parts.append(f"{len(lost.named)} array task(s) produced NO report: {named}")
    if lost.unnamed:
        parts.append(
            f"{lost.unnamed} of {lost.unnamed_of} array task(s) produced NO report"
        )
    if lost.older_positions:
        parts.append(
            f"{len(lost.older_positions)} with only a report older than that array: "
            f"{', '.join(lost.older_positions[:6])}"
        )
    return {
        "stage": stage,
        "status": status,
        "checkpoint": worst["checkpoint"],
        "updated_at": newest["updated_at"],
        "ran_at": newest["ran_at"],
        **{
            field: max(r.get(field) or "" for r in per_shard)
            for field in ("outputs_changed_at", *EXPORT_PART_TIMES.values())
        },
        "message": "; ".join(parts),
        "return_code": worst["return_code"],
        "pid": worst["pid"],
        "host": hosts[0] if len(hosts) == 1 else "",
        "hosts": hosts,
        "shards": len(shards),
        "manifest": newest.get("manifest", ""),
        "pixi_env": newest.get("pixi_env", ""),
        "friendchip_version": newest.get("friendchip_version", ""),
        "positions_ok": ok_positions,
        "positions_not_ok": bad_positions,
        "positions_silent": silent,
        "tasks_silent": lost.named,
        "tasks_silent_unnamed": lost.unnamed,
        "disabled": all(r.get("disabled") for r in per_shard),
        "wrote_nothing": all(r.get("wrote_nothing") for r in per_shard),
        "unfinished_elsewhere": unfinished_elsewhere,
    }


def _unfinished_elsewhere(
    whole_row: Mapping[str, Any], shard_rows: Sequence[Mapping[str, Any]]
) -> list[str]:
    """The other hosts whose unfinished shards are all that keeps a stage with a
    whole-stage ``ok`` from reading ``ok``, else [].

    *shard_rows* are the shards the fold keeps beside the whole-stage report:
    the ones whose own ``updated_at`` is later than its. Each must read ``ok``,
    or be a shard with no result (``return_code: null``) written by a process on
    a named host that is not this one; whether that run still goes or was killed
    cannot be told from here. A shard of this host, a failed or partial one, or
    a whole-stage report that is not ``ok`` (or did nothing, the stage being
    switched off) gives []. An array's tasks that never reported do not change
    the answer: beside an unfinished task of theirs they may still be queued
    there, and starting the stage here would run over them.
    """
    if whole_row["status"] != STATUS_OK or whole_row["disabled"]:
        return []
    here = socket.gethostname()
    hosts: set[str] = set()
    for row in shard_rows:
        if row["status"] == STATUS_OK:
            continue
        if row["status"] != STATUS_UNKNOWN or row["host"] in ("", here):
            return []
        hosts.add(row["host"])
    return sorted(hosts)


def _stage_liveness(data: Mapping[str, Any]) -> str:
    """Is the process that wrote this report still running? One of:

    ``live`` / ``dead`` — checked, and answered.
    ``unchecked`` — the report predates the process record, so nothing
    can be said; the caller keeps the historical "never finished" reading, which
    is right for every report already on disk.
    ``unknown`` — a record IS present but this machine cannot verify it: another
    host, or no psutil. A pid from another machine names an unrelated process
    here, so checking it would be worse than not checking it.
    """
    proc = data.get("process")
    if not isinstance(proc, Mapping):
        return "unchecked"
    pid = proc.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool):
        return "unchecked"
    if str(proc.get("host") or "") != socket.gethostname():
        return "unknown"
    if _psutil() is None:
        return "unknown"
    actual = _process_start_time(pid)
    if actual is None:
        return "dead"
    recorded = proc.get("started_at")
    if isinstance(recorded, (int, float)) and not isinstance(recorded, bool):
        # Same pid, different start time = a recycled pid, i.e. somebody else.
        # 1 s of slack: create_time is float seconds and survives a JSON round trip.
        return "live" if abs(actual - float(recorded)) < 1.0 else "dead"
    return "live"


def _status_row(stage: str, data: dict[str, Any] | None) -> dict[str, Any]:
    if data is None:
        return {
            "stage": stage,
            "status": STATUS_MISSING,
            "checkpoint": "",
            "updated_at": "",
            "ran_at": "",
            "outputs_changed_at": "",
            **dict.fromkeys(EXPORT_PART_TIMES.values(), ""),
            "message": "",
            "return_code": None,
            "pid": None,
            "host": "",
            "hosts": [],
            "shards": 0,
            "manifest": "",
            "pixi_env": "",
            "friendchip_version": "",
            "positions_ok": [],
            "positions_not_ok": [],
            "positions_silent": [],
            "tasks_silent": [],
            "tasks_silent_unnamed": 0,
            "disabled": False,
            "wrote_nothing": False,
            "unfinished_elsewhere": [],
        }
    rc = data.get("return_code")
    checkpoint = str(data.get("checkpoint") or "")
    if rc is None:
        # rc=None is the only signal an OOM-killed / SIGKILLed stage leaves (its
        # report never moves past "started") — but a stage that has not finished
        # YET looks identical, so ask the writing process first.
        liveness = _stage_liveness(data)
        if liveness == "live":
            status = STATUS_RUNNING
        elif liveness == "unknown":
            status = STATUS_UNKNOWN
        else:
            status = STATUS_NEVER_FINISHED
    elif rc != 0:
        status = STATUS_FAILED
    elif checkpoint == "partial":
        # rc CANNOT express this: a best-effort partial run keeps rc=0 by an
        # explicit decision, so `verified` vs `partial` is the only place the
        # difference survives.
        status = STATUS_PARTIAL
    else:
        status = STATUS_OK
    proc = data.get("process")
    host = str(proc.get("host") or "") if isinstance(proc, Mapping) else ""
    return {
        "stage": stage,
        "status": status,
        "checkpoint": checkpoint,
        "updated_at": str(data.get("updated_at") or ""),
        # A report from before `ran_at` was written ran when it was written.
        "ran_at": str(data.get("ran_at") or data.get("updated_at") or ""),
        "outputs_changed_at": _recorded_change_time(data),
        # An export's two parts apart, for `stale_downstream`; any
        # other stage's read as its one time. Not in `status --json`.
        **{
            field: _recorded_part_time(data, field)
            for field in EXPORT_PART_TIMES.values()
        },
        "message": str(data.get("message") or ""),
        "return_code": rc,
        "pid": proc.get("pid") if isinstance(proc, Mapping) else None,
        "host": host,
        "hosts": [host] if host else [],
        "shards": 0,
        # Which checkout wrote it ("" on a report from before reports recorded
        # it).
        "manifest": _proc_text(proc, "manifest"),
        "pixi_env": _proc_text(proc, "pixi_env"),
        "friendchip_version": _proc_text(proc, "friendchip_version"),
        "positions_ok": [],
        "positions_not_ok": [],
        "positions_silent": [],
        "tasks_silent": [],
        "tasks_silent_unnamed": 0,
        # A stage the config switched off: its "ok" says nothing about
        # outputs, so the stale and suspect checks pass over it.
        "disabled": rc == 0 and is_disabled(data.get("details")),
        # A failed run that recorded it wrote nothing: its readers
        # read what was there before it.
        "wrote_nothing": rc not in (None, 0)
        and _run_wrote_nothing(data.get("details")),
        "unfinished_elsewhere": [],
    }


def _proc_text(proc: Any, key: str) -> str:
    """A text field of a report's ``process`` block, "" when absent."""
    if not isinstance(proc, Mapping):
        return ""
    value = proc.get(key)
    return str(value) if value else ""


def stage_status(config: Mapping[str, Any], stage: str) -> dict[str, Any]:
    """One stage's status row, the same row `friendchip status` prints.

    Ask here whether a stage finished. ``return_code`` alone misses a running stage
    (``null``) and a ``partial`` one (0), and the whole-stage report alone misses a
    later ``--positions`` run that failed.

    The row folds the whole-stage report and every ``--positions`` shard
    (`read_stage_reports`). It holds ``status`` (ok, partial, failed, never finished,
    running, unknown or not run), ``return_code``, ``message``, ``updated_at`` and:

    - ``whole_report``: a whole-stage report is on record;
    - ``coverage_known``: that, or the config's ``positions.selected`` names the
      positions. Without either, an ``ok`` covers only the positions the shards saw;
    - ``whole_row``: the whole-stage report's own row, or None;
    - ``unfinished_elsewhere``: the other hosts whose unfinished shards alone keep the
      stage from ``ok``.

    Args:
        config: The experiment config. An unset directory, no readable report, or a
            stage switched on since a run that was switched off gives ``not run``.
        stage: The stage name, as the report file is named (``segmentation``).
    """
    whole, shards = _collect_reports(config, stage)
    record = whole.get(stage)
    row = _aggregate_row(config, stage, record, shards.get(stage, []))
    if row["disabled"]:
        # A run that did nothing is done only while the stage stays off: once
        # switched on, `batch` must run it, not skip it on that "ok".
        from friendchip.stages.registry import stage_switched_off

        if not stage_switched_off(config, stage):
            row = _status_row(stage, None)
            record = None
    row["whole_report"] = record is not None
    row["whole_row"] = _status_row(stage, record) if record is not None else None
    row["coverage_known"] = record is not None or bool(_requested_positions(config))
    return row


# Which stages consume another's output. This is not the pipeline order. Add only
# checked edges: a missing edge only means no warning.
# `TheConsumerMapFollowsWhatTheRunnersReadTests` holds the proximity, growth_analysis
# and export edges to each runner's source, both ways. The rest follow each runner's
# documented inputs. The map is static: an edge stands whatever a setting
# says. A read under a setting that is off by default goes in
# `CONDITIONAL_CONSUMES`.
STAGE_CONSUMES: dict[str, tuple[str, ...]] = {
    # The direct reads of Tiff/, Denoised_images/ and Segmentation_masks/ are
    # listed too. bio2tiff and denoising are not in the pipeline order;
    # their reports are rows whenever they exist, and an absent one flags nothing.
    # The denoised set is read only under a setting that is off by default, so
    # every `denoising` edge is in `CONDITIONAL_CONSUMES`.
    "denoising": ("bio2tiff",),
    "segmentation": ("bio2tiff",),
    "tracking": ("segmentation",),
    # The masks it measures and the Tiff/ intensities, beside the tracking tables.
    "lineage": ("tracking", "segmentation", "bio2tiff"),
    # Every growth analysis reads Tracking/<pos>/<ch>/lineage/.
    "proximity": ("lineage",),
    # Its interface scopes and partner_effect read proximity_strack.csv.
    # Tiff/_frame_times.json is the clock of every fit.
    "growth_analysis": ("lineage", "proximity", "bio2tiff"),
    # The cleaned `track_output_strack_updated.csv` these read is WRITTEN by
    # growth_analysis, and the interface scopes select by the proximity table —
    # so a re-run of either makes them stale.
    # The four below also read the Tiff/_frame_times.json clock.
    "growth_time_analysis": ("lineage", "growth_analysis", "proximity", "bio2tiff"),
    # Its partner_effect fit reads proximity_strack.csv.
    "growth_radius_analysis": ("lineage", "growth_analysis", "proximity"),
    "growth_depth_analysis": ("lineage", "growth_analysis", "proximity", "bio2tiff"),
    "single_cell_analysis": ("lineage", "proximity", "growth_analysis", "bio2tiff"),
    "lineage_selection": ("lineage", "growth_analysis", "bio2tiff"),
    # Also the radius stage's interaction-range table (the ℓ_s cross-check).
    "interaction_model": ("lineage", "growth_analysis", "growth_radius_analysis"),
    # Reads growth_data.csv from growth_analysis; its violins pick each interface's
    # cells by the proximity table.
    "growth_significance": ("growth_analysis", "proximity"),
    "growth_model": ("growth_analysis",),
    "growth_movies": ("lineage", "growth_analysis"),
    # The label stack (tracking_strack.h5) is lineage's; the rates
    # (track_output_strack_updated.csv) and the scope record (growth_scopes.json)
    # are growth_analysis's; the interface cells are the proximity table's
    # (interface_verdicts); the radius R is each condition's manifest.json under
    # radius_analysis/.
    "growth_radius_movies": (
        "lineage",
        "growth_analysis",
        "proximity",
        "growth_radius_analysis",
    ),
    # Masks, not tables.
    "accessory_masks": ("segmentation",),
    # The frames it measures flow on: Tiff/ (the denoised set when configured:
    # `CONDITIONAL_CONSUMES`).
    "optical_flow": ("segmentation", "bio2tiff"),
    # The flux is integrated over the masks, on the Tiff/_frame_times.json clock.
    "growth_of": ("optical_flow", "segmentation", "bio2tiff"),
    # L1/L2 validate what `lineage` wrote; L3 and the L4 montage validate the
    # CLEANED table `growth_analysis` writes (`track_output_strack_updated.csv`)
    # — QC-ing raw STRACK over-reports faults, so the cleaned one is deliberate.
    # That makes growth_analysis an INPUT here, which is why this stage now runs
    # after it. L2b re-registers the label stack against the mask and
    # Tiff/ frames themselves.
    "data_quality": ("lineage", "growth_analysis", "segmentation", "bio2tiff"),
    # A side tool outside the registry that writes a whole-stage report all the
    # same, so it is a row: the Tiff/ frames and crop/stab sidecars.
    # The denoised set under `tiff_source: crop_stab_denoised`, and lineage's
    # label stack and the cleaned table under `paint: cell`, are
    # `CONDITIONAL_CONSUMES`. growth_aggregate and growth_database read
    # Tiff/_frame_times.json too, but write no per-experiment report: their
    # staleness is `friendchip study status`'s.
    "movies": ("bio2tiff",),
}


# Which part of the export a stage with a `bio2tiff` edge reads,
# beside the map, whose edge stands for either. A stage in neither set reads the
# frames alone. `TheConsumerMapFollowsWhatTheRunnersReadTests` derives both sets
# from the runners' source.
#: The stages that read the export's clock (``Tiff/_frame_times.json``) and
#: nothing else of it: a change of the frames reaches them through lineage or
#: optical_flow.
CLOCK_ONLY_READERS = frozenset({"growth_time_analysis", "growth_of"})
#: The stages that read the clock and the frames. data_quality re-registers the
#: masks on the frames and draws them; lineage_selection's records hold each
#: chamber's wall as it was measured on the Phase frames; the other three measure
#: it where no reading is recorded (`measure_back_walls`).
CLOCK_AND_FRAMES_READERS = frozenset(
    {
        "growth_analysis",
        "growth_depth_analysis",
        "single_cell_analysis",
        "lineage_selection",
        "data_quality",
    }
)


def _input_changed_at(stage: str, upstream: str, row: Mapping[str, Any]) -> str:
    """When what *stage* reads of *upstream* last changed, from *upstream*'s status
    row: for an export, the part the stage reads (`CLOCK_ONLY_READERS`,
    `CLOCK_AND_FRAMES_READERS`, else the frames), and the later of the two for a
    reader of both, which is the export's last change."""
    field = "outputs_changed_at"
    if upstream == "bio2tiff" and stage not in CLOCK_AND_FRAMES_READERS:
        clock = stage in CLOCK_ONLY_READERS
        field = EXPORT_PART_TIMES["clock_changed" if clock else "frames_changed"]
    # "" on a reader's row is "not known" (`_recorded_change_time`), which is
    # never stale; a row without the key is from a caller's own table.
    for key in (field, "outputs_changed_at", "updated_at"):
        if key in row:
            return str(row[key] or "")
    return ""


#: The enumerated setting that turns the movies' cell paint on: a channel of
#: ``movies.channels`` whose ``paint`` is ``cell``.
MOVIES_CELL_PAINT_SETTING = "movies.channels.*.paint"


def _a_movie_paints_cells(config: Mapping[str, Any]) -> bool:
    """Whether a movie paints its cells by reporter reading (``paint: cell``).

    That mode reads lineage's label stack and growth_analysis's cleaned table.

    The movies reports on record decide first (`_reports_on_record`). Each names the
    channels it painted per cell (``details["cell_painted_channels"]``), after the
    renderer's refusals. A paint changed since the render is therefore read as it was
    drawn. The config decides only when no report names a channel and one of them does
    not carry the key, or when none is on record (`_config_paints_cells`).

    From the config, the drawn channels must be the renderer's
    (``movies._resolve_active_channels``); a parity test holds the two together. Reports
    are only read here: no work is decided from them ([INV-21]).

    Never raises. A paint the renderer would warn about reads as ``image``, and an
    ``enabled`` that is no bool reads as on.
    """
    recorded = _movie_cell_paint_record(config)
    if recorded is not None:
        return recorded
    return _config_paints_cells(config)


#: The movies report's ``details`` key naming the channels the render painted
#: per cell (always present on a run that wrote a movie, possibly empty).
CELL_PAINTED_CHANNELS = "cell_painted_channels"


def _movie_cell_paint_record(config: Mapping[str, Any]) -> bool | None:
    """Whether the movies on record painted cells, or None when a record does not
    say: no report on record, an unreadable one, or one written before the
    renderer recorded `CELL_PAINTED_CHANNELS`."""
    records = _reports_on_record(config, "movies")
    if not records:
        return None
    predates = False
    for record in records:
        details = record.get("details")
        painted = (
            details.get(CELL_PAINTED_CHANNELS) if isinstance(details, Mapping) else None
        )
        if not isinstance(painted, list):
            predates = True
        elif painted:
            return True
    return None if predates else False


def _config_paints_cells(config: Mapping[str, Any]) -> bool:
    """Whether the config as it stands has a drawn channel paint its cells: the
    fallback of `_a_movie_paints_cells` for a movie whose report does not say."""
    from friendchip.image.channels import is_phase_channel
    from friendchip.io.names import name_list
    from friendchip.runners._helpers.scope import config_choice, config_switch

    movies = config.get("movies")
    channels = movies.get("channels") if isinstance(movies, Mapping) else None
    if not isinstance(channels, Mapping):
        return False

    def drawn(name: str, default: bool) -> bool:
        # A value that is no bool is the renderer's to refuse, never status's,
        # so it reads as on.
        return config_switch(
            config,
            "movies.channels.*.enabled",
            name=name,
            default=default,
            invalid=True,
        )

    section = config.get("channels")
    selected = name_list(
        section.get("selected") if isinstance(section, Mapping) else None
    )
    names = [
        ch
        for ch in selected
        # An entry with no `enabled` is drawn (the renderer's default for a
        # present entry); no entry at all is the Movies tab's: Phase off.
        if drawn(ch, ch in channels or not is_phase_channel(ch))
    ]
    if not names:
        if any(ch not in channels and is_phase_channel(ch) for ch in selected):
            return False
        names = [str(ch) for ch in channels if drawn(str(ch), True)]
    return any(
        config_choice(config, MOVIES_CELL_PAINT_SETTING, name=ch, warn=False) == "cell"
        for ch in names
    )


#: The setting that has segmentation read the denoised set.
SEGMENTATION_DENOISED_SETTING = "segmentation.use_denoised"
#: The setting that has optical flow read a denoised set: a method name.
OPTICAL_FLOW_DENOISED_SETTING = "optical_flow.denoised_method"
#: ... under which tracking links by the Phase images, not the masks alone.
TRACKING_METHOD_SETTING = "tracking.method"
#: The enumerated setting whose ``crop_stab_denoised`` has the movies read the
#: denoised set.
MOVIES_SOURCE_SETTING = "movies.tiff_source"
#: The ``movies.tiff_source`` values that read the denoised set (the renderer's
#: ``_READS_DENOISED``, held to it by a parity test).
MOVIES_DENOISED_SOURCES = frozenset({"crop_stab_denoised"})


def _segmentation_reads_denoised(config: Mapping[str, Any]) -> bool:
    """Whether segmentation reads the denoised set: ``segmentation.use_denoised``,
    read by `config_switch` as the runner reads it. A value that is no bool is
    the runner's to refuse, so it reads as on here, never a raise."""
    from friendchip.runners._helpers.scope import config_switch

    return config_switch(
        config, SEGMENTATION_DENOISED_SETTING, default=False, invalid=True
    )


def _tracking_reads_the_images(config: Mapping[str, Any]) -> bool:
    """Whether tracking reads the exported Phase frames: only PackTrack does."""
    from friendchip.runners._helpers.scope import config_choice

    return config_choice(config, TRACKING_METHOD_SETTING, warn=False) == "packtrack"


def _optical_flow_reads_denoised(config: Mapping[str, Any]) -> bool:
    """Whether optical flow asks for a denoised set: a non-empty
    ``optical_flow.denoised_method``, as the runner's scope reads it (a set it
    cannot find falls back to the raw frames, with a warning)."""
    section = config.get("optical_flow")
    method = section.get("denoised_method") if isinstance(section, Mapping) else None
    return bool(str(method or ""))


#: The movies report's ``details`` key naming the ``movies.tiff_source`` the
#: movies were drawn from (always present on a run that wrote a movie).
MOVIES_DRAWN_SOURCE = "tiff_source"


def _movies_read_denoised(config: Mapping[str, Any]) -> bool:
    """Whether the movies read the denoised set: their source is one of
    `MOVIES_DENOISED_SOURCES`.

    What the movies on disk were drawn from comes first, as for the cell paint
    (`_a_movie_paints_cells`): each movies report on record names its source
    (`MOVIES_DRAWN_SOURCE`), and one drawn from the denoised set is enough. The
    config as it stands, ``movies.tiff_source`` read by `config_choice` as the
    renderer reads it, decides only when a report predates the key or none is on
    record."""
    from friendchip.runners._helpers.scope import config_choice

    drawn = [
        details.get(MOVIES_DRAWN_SOURCE) if isinstance(details, Mapping) else None
        for details in (
            record.get("details")
            for record in _reports_on_record(config, "movies") or []
        )
    ]
    if any(source in MOVIES_DENOISED_SOURCES for source in drawn if source):
        return True
    if drawn and all(drawn):
        return False
    return (
        config_choice(config, MOVIES_SOURCE_SETTING, warn=False)
        in MOVIES_DENOISED_SOURCES
    )


#: Edges a setting turns on, beside the static `STAGE_CONSUMES`:
#: ``{stage: {upstream: setting}}``, the read happening only where the setting
#: (a key of `_READ_CONDITIONS`) says so for this config. A read
#: made only under a setting that is off by default belongs here, never in the
#: static map, or status names it against every experiment that leaves the
#: setting off. Status reads them with the experiment's config
#: (`consumer_map`); without one, only the static map stands. `friendchip
#: describe --json` gives each registry stage's static ``reads`` and, beside
#: them, these as ``reads_when`` (upstream to setting).
CONDITIONAL_CONSUMES: dict[str, dict[str, str]] = {
    "segmentation": {"denoising": SEGMENTATION_DENOISED_SETTING},
    "tracking": {"bio2tiff": TRACKING_METHOD_SETTING},
    "optical_flow": {"denoising": OPTICAL_FLOW_DENOISED_SETTING},
    "movies": {
        "lineage": MOVIES_CELL_PAINT_SETTING,
        "growth_analysis": MOVIES_CELL_PAINT_SETTING,
        "denoising": MOVIES_SOURCE_SETTING,
    },
}

#: The test of each setting `CONDITIONAL_CONSUMES` names, on the config.
_READ_CONDITIONS: dict[str, Callable[[Mapping[str, Any]], bool]] = {
    MOVIES_CELL_PAINT_SETTING: _a_movie_paints_cells,
    SEGMENTATION_DENOISED_SETTING: _segmentation_reads_denoised,
    TRACKING_METHOD_SETTING: _tracking_reads_the_images,
    OPTICAL_FLOW_DENOISED_SETTING: _optical_flow_reads_denoised,
    MOVIES_SOURCE_SETTING: _movies_read_denoised,
}


def consumer_map(
    config: Mapping[str, Any] | None = None,
) -> dict[str, tuple[str, ...]]:
    """``{stage: (upstream, ...)}``: the stages each stage reads, for this config.

    The static `STAGE_CONSUMES`, plus each edge of `CONDITIONAL_CONSUMES` whose
    setting turns the read on in ``config``. REPORTING ONLY ([INV-21]): status
    reads it to say which records outlived their inputs, and nothing decides work
    from it.

    Args:
        config: The experiment config the conditional edges are judged on;
            `None` gives the static map alone.
    """
    edges = {stage: tuple(reads) for stage, reads in STAGE_CONSUMES.items()}
    if config is None:
        return edges
    for stage, reads in CONDITIONAL_CONSUMES.items():
        extra = tuple(
            upstream
            for upstream, setting in reads.items()
            if _READ_CONDITIONS[setting](config)
            and upstream not in edges.get(stage, ())
        )
        if extra:
            edges[stage] = edges.get(stage, ()) + extra
    return edges


#: The stages that honour `growth_analysis.excluded_positions` and name it in
#: their report's ``details["declared_excluded"]``.
DECLARATION_STAGES = (
    "growth_analysis",
    "data_quality",
    "growth_time_analysis",
    "growth_radius_analysis",
    "growth_depth_analysis",
    "growth_significance",
    "single_cell_analysis",
    "interaction_model",
    "lineage_selection",
    "growth_model",
)


#: The stages that honour `acquisition.reporter_excluded_positions` in their
#: reporter readout and name it in ``details["reporter_excluded"]``.
REPORTER_DECLARATION_STAGES = (
    "data_quality",
    "growth_depth_analysis",
    "single_cell_analysis",
    "lineage_selection",
)


#: The stages whose level statistics go through the coupled replicate gate
#: and name what it left out in ``details["coupled_excluded"]``
#: (always present, possibly empty): a successful report without that key ran
#: BEFORE the gate existed. ``data_quality`` honours the declaration only.
COUPLED_GATE_STAGES = (
    "growth_analysis",
    "growth_time_analysis",
    "growth_radius_analysis",
    "growth_depth_analysis",
    "growth_significance",
    "single_cell_analysis",
    "interaction_model",
    "lineage_selection",
    "growth_model",
)


def _ran_under_another(
    judged: Sequence[Mapping[str, Any]], key: str, current: Mapping[str, str]
) -> dict[str, str] | None:
    """The first ``details[key]`` among *judged* that names another set of
    ``{position: reason}`` than *current* (absent reads as none), else None.
    A value that is no mapping is not judged."""
    for details in judged:
        under = details.get(key) or {}
        if isinstance(under, Mapping) and dict(under) != dict(current):
            return {str(k): str(v) for k, v in under.items()}
    return None


def declaration_status(
    config: Mapping[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """The declared exclusions, and the stages that last ran under a different
    declaration.

    The statistics of such a stage still include a position excluded since, or leave out
    one restored. Every report its status row folds is judged, and the first
    that differs is named. Keys:

    - ``declared`` (``{"Pos02": reason}``), ``error``;
    - ``stale``: ``[(stage, ran_under)]``;
    - ``reporter_declared``, ``reporter_stale``: the same for
      ``acquisition.reporter_excluded_positions``;
    - ``coupled_stale``: stages that ran before the coupled replicate gate, where the
      experiment arms it;
    - ``details_lost``: stages whose report holds only a verification, so the gates
      their run applied cannot be read. They are not judged stale.

    A stage that skipped applied nothing and is not judged. Nothing is
    decided from a report here ([INV-21]).

    Args:
        config: The experiment config: the exclusions, ``analysis.factors.dose_splits``
            and ``source_directory``. Strain roles come from the identity record, never
            the live sheet.
        rows: The status rows of :func:`read_stage_reports` (``stage``,
            ``status``, ``updated_at``, …); not mutated. Only stages whose
            status is ``ok`` are judged.
    """
    from friendchip.runners._helpers.factors import (
        DeclaredExclusionError,
        coupling_armed,
        declared_exclusion_details,
        replicate_gate,
        reporter_exclusion_details,
        reporter_exclusions,
    )
    from friendchip.runners._helpers.scope import (
        fluorescence_is_expression,
        reporter_channels,
    )

    try:
        gate = replicate_gate(config, read_sheet=False)
        declared = declared_exclusion_details(gate)
        # Read whatever the mode, as every stage reads it (an unreadable entry
        # refuses them all); listed only when there are reporters.
        reporter_declared = reporter_exclusion_details(reporter_exclusions(config))
        # A quoted switch is read as off here, warned once: every stage refuses
        # it, and status must still answer.
        if not fluorescence_is_expression(config, invalid=False) or not (
            reporter_channels(config)
        ):
            reporter_declared = {}
        error = ""
    except DeclaredExclusionError as exc:
        return {
            "declared": {},
            "error": str(exc),
            "stale": [],
            "coupled_stale": [],
            "reporter_declared": {},
            "reporter_stale": [],
            "details_lost": [],
        }
    armed = coupling_armed(gate)
    stale: list[tuple[str, dict[str, str]]] = []
    coupled_stale: list[str] = []
    reporter_stale: list[tuple[str, dict[str, str]]] = []
    details_lost: list[str] = []
    for row in rows:
        stage = row["stage"]
        if stage not in DECLARATION_STAGES or row["status"] != STATUS_OK:
            continue
        # Every report on record, never the whole-stage one alone: a stage run
        # over `--positions` only has none, and a shard written after it ran part
        # of the stage again under the declaration of its own day.
        # One that cannot be read leaves the stage unjudged.
        judged: list[Mapping[str, Any]] = []
        for data in _reports_on_record(config, stage) or []:
            details = data.get("details")
            # A record with no details at all is a skip written before skips said
            # so in their details (every run that applies its gates records
            # them), so it is not judged, as a skip is not;
            # nor is one a verify has since passed.
            if (
                not isinstance(details, Mapping)
                or not details
                or details.get("skipped")
                or details.get(RUN_RECORDED_NO_DETAILS)
            ):
                continue
            judged.append(details)
        # Only a verification: the run's details were lost after it ran.
        if any(set(details) == {"verification"} for details in judged):
            details_lost.append(stage)
            continue
        if (
            armed
            and stage in COUPLED_GATE_STAGES
            and any("coupled_excluded" not in details for details in judged)
        ):
            coupled_stale.append(stage)
        if stage in REPORTER_DECLARATION_STAGES:
            under = _ran_under_another(judged, "reporter_excluded", reporter_declared)
            if under is not None:
                reporter_stale.append((stage, under))
        under = _ran_under_another(judged, "declared_excluded", declared)
        if under is not None:
            stale.append((stage, under))
    return {
        "declared": declared,
        "error": error,
        "stale": stale,
        "coupled_stale": coupled_stale,
        "reporter_declared": reporter_declared,
        "reporter_stale": reporter_stale,
        "details_lost": details_lost,
    }


def _lineage_glow_verdicts(
    config: Mapping[str, Any], rows: list[dict[str, Any]]
) -> tuple[list[Mapping[str, Any]], list[str]]:
    """``(raised, left_out)``: the reporter background verdicts of lineage's
    reports on record, each position's from the newest report that compared it.

    The reports on record are the ones status folds into lineage's row: the
    whole-stage report, and every shard a run `--positions` narrowed wrote after
    it (`_shards_on_record`). A shard's check for one reporter compared the
    positions it built (its ``scope``) and the ones it read from earlier tables
    (``positions_from_earlier_runs``), unless that check was ``not_assessed``
    (too few positions, no positive cell signal), which compared nothing. A
    (position, reporter) a check compared is decided by it, not by an older
    report. ``raised`` is each (position, reporter)'s newest deciding report's
    ``details.reporter_background_raised`` entry; ``left_out`` the
    ``reporter_background_check[*].earlier_tables_left_out`` entries
    (``"PosNN/<channel>/<split>: <reason>"``) of positions no newer report's
    check, for any reporter, compared, one per table. Both empty unless lineage's status row is ``ok`` or
    ``partial``; an unreadable report is skipped. Never raises.
    """
    row = next((r for r in rows if r["stage"] == "lineage"), None)
    root = report_directory(config)
    if row is None or row["status"] not in (STATUS_OK, STATUS_PARTIAL) or root is None:
        return [], []
    records: list[Mapping[str, Any]] = []
    cutoff: str | None = None
    whole = existing_stage_report_path(config, "lineage")
    if whole is not None and whole.is_file():
        data = _read_report(whole)
        if data is not None:
            records.append(data)
            cutoff = str(data.get("updated_at") or "")
    shards = [
        data
        for path in sorted(root.glob("lineage.scope-*.json"))
        if (data := _read_report(path)) is not None
        and (cutoff is None or str(data.get("updated_at") or "") > cutoff)
    ]
    records.extend(_shards_on_record(shards, _requested_positions(config)))
    records.sort(key=lambda d: str(d.get("updated_at") or ""), reverse=True)

    decided: set[tuple[str, str]] = set()  # (position, reporter)
    rechecked: set[str] = set()  # positions some reporter's check compared
    raised: dict[tuple[str, str], Mapping[str, Any]] = {}
    left_out: dict[str, str] = {}
    for record in records:
        details = record.get("details")
        if not isinstance(details, Mapping):
            details = {}
        check = details.get("reporter_background_check")
        infos = (
            {str(r): i for r, i in check.items() if isinstance(i, Mapping)}
            if isinstance(check, Mapping)
            else {}
        )
        for entry in details.get("reporter_background_raised") or ():
            if not isinstance(entry, Mapping):
                continue
            key = (str(entry.get("position")), str(entry.get("reporter")))
            if key not in decided:
                raised.setdefault(key, entry)
        for info in infos.values():
            for item in info.get("earlier_tables_left_out") or ():
                if not isinstance(item, str):
                    continue
                table = item.partition(": ")[0]
                if table.split("/", 1)[0] not in rechecked:
                    left_out.setdefault(table, item)
        scope = record.get("scope")
        if not isinstance(scope, Mapping):
            break  # the whole-stage report is the oldest on record
        built = [str(p) for p in scope.get("positions") or ()]
        for reporter, info in infos.items():
            if "not_assessed" in info:
                continue  # this check compared nothing
            compared = {
                *built,
                *(str(p) for p in info.get("positions_from_earlier_runs") or ()),
            }
            decided.update((p, reporter) for p in compared)
            rechecked.update(compared)
    return [raised[k] for k in sorted(raised)], [left_out[k] for k in sorted(left_out)]


def reporter_background_status(
    config: Mapping[str, Any], rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The positions lineage's reports on record name with a raised
    outside-chamber reporter background, each marked ``declared`` when
    ``acquisition.reporter_excluded_positions`` already leaves its reporter
    readout out. Read from ``details.reporter_background_raised`` of the newest
    report that compared the position, a run `--positions` narrowed included
    (`_lineage_glow_verdicts`); a report from before the check has
    none, so nothing is named. A report is read, never a decision made from it
    ([INV-21]); never raises.

    Args:
        config: The experiment config; its ``source_directory`` locates lineage's
            reports, and its reporter-only exclusions mark ``declared``.
        rows: The status rows of :func:`read_stage_reports`; not mutated. Only a
            lineage row whose status is ``ok`` or ``partial`` is read.
    """
    from friendchip.runners._helpers.factors import (
        DeclaredExclusionError,
        reporter_exclusion_details,
        reporter_exclusions,
    )

    raised, _left_out = _lineage_glow_verdicts(config, rows)
    if not raised:
        return []
    try:
        declared = reporter_exclusion_details(reporter_exclusions(config))
    except DeclaredExclusionError:
        declared = {}
    return [
        {**entry, "declared": str(entry.get("position")) in declared}
        for entry in raised
    ]


def reporter_background_not_rechecked(
    config: Mapping[str, Any], rows: list[dict[str, Any]]
) -> list[dict[str, str]]:
    """The lineage tables a run `--positions` narrowed left out of its reporter
    background check because their record says they were built under other
    settings, as ``{position, table, reason}``, one per table.

    Such a run compares its positions with the others' earlier tables, leaving
    out one whose record contradicts the current settings
    (``details.reporter_background_check[*].earlier_tables_left_out``), so a
    position an earlier run named raised would go unchecked without a word.
    Read from the shards on record (`_lineage_glow_verdicts`); a table whose
    position a newer report compared is not named. A report from before the list
    has none, so nothing is named; a report is read, never a decision made from
    it ([INV-21]); never raises.

    Args:
        config: The experiment config; its ``source_directory`` locates
            lineage's reports.
        rows: The status rows of :func:`read_stage_reports`; not mutated. Only a
            lineage row whose status is ``ok`` or ``partial`` is read.
    """
    _raised, left_out = _lineage_glow_verdicts(config, rows)
    named: list[dict[str, str]] = []
    for item in left_out:
        table, _sep, reason = item.partition(": ")
        named.append(
            {
                "position": table.split("/", 1)[0],
                "table": table,
                "reason": reason,
            }
        )
    return named


def montage_review_status(
    config: Mapping[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """[INV-26]: `io.montage_review.review_state`, asked only once data_quality
    has run to success (a failed or absent one has a louder line already).

    One classifier for `friendchip status` and the webapp's Pipeline Status, so
    the two never disagree about whether a look is owed.

    Args:
        config: The experiment config; its ``source_directory`` locates the
            data_quality montage. ``None`` comes back when it is unset.
        rows: The status rows of :func:`read_stage_reports` (``stage``,
            ``status``, ``updated_at``, …); not mutated.
    """
    from friendchip.config.adapters import source_dir_path
    from friendchip.io.montage_review import review_state

    dq = next((r for r in rows if r["stage"] == "data_quality"), None)
    source = source_dir_path(config)
    if dq is None or dq["status"] not in (STATUS_OK, STATUS_PARTIAL) or source is None:
        return None
    return review_state(source)


def distance_name_collision_status(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The radius bundle names that configured distances share.

    Derived from the config's ``growth_radius_analysis.distances_microns`` by the
    rule the radius stage names its bundles with (`io.scopes.radius_bundle_collisions`),
    so a collision is named before the stage runs and stops being named once the
    list is fixed, whatever the stage's last report recorded. The first distance
    listed gets the ``manual_<R>um`` bundle and the others none. One entry per
    name, ``{"bundle", "measured_um", "unmeasured_um"}``; empty when there is
    none. Never raises.

    Args:
        config: The experiment config, as a stage reads it.
    """
    from friendchip.io.scopes import radius_bundle_collisions

    section = config.get("growth_radius_analysis")
    raw = section.get("distances_microns") if isinstance(section, Mapping) else None
    return [
        {"bundle": name, "measured_um": shared[0], "unmeasured_um": shared[1:]}
        for name, shared in radius_bundle_collisions(raw).items()
    ]


def _unread_table_lines(
    config: Mapping[str, Any], verdict: Mapping[str, Any]
) -> list[str]:
    """One line per advisory check of data_quality's verdict that went on without
    a lineage table it could not read, worded by the one builder
    the stage's own message uses (`unread_table_lines`).
    """
    from friendchip.runners._helpers import unread_table_lines

    def block(name: str) -> Mapping[str, Any]:
        found = verdict.get(name)
        return found if isinstance(found, Mapping) else {}

    return unread_table_lines(
        config,
        searches=(block("medium_switch"), block("steady_state")),
        crops_not_read=block("crop_walls").get("positions_not_read") or [],
    )


def data_quality_status(
    config: Mapping[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """What data_quality's verdict says, read from the verdict file the study
    readers read, once data_quality has run to success.

    A job that raised or found no rows, or a split whose every job did, makes the
    verdict REVIEW NEEDED, and a false verdict takes the acquisition out of the
    study statistics; this names those gaps. A verdict written before the gaps
    gated it can read ``trustworthy`` beside them (``predates_gate``): re-running
    data_quality rewrites it. Never raises; ``None`` when there is nothing to say.

    Args:
        config: The experiment config; its ``source_directory`` locates the
            verdict. ``None`` comes back when it is unset.
        rows: The status rows of :func:`read_stage_reports` (``stage``,
            ``status``, ``updated_at``, …); not mutated.
    """
    from friendchip.config.adapters import source_dir_path
    from friendchip.io.montage_review import ANALYSIS_DIR_NAME
    from friendchip.io.scopes import data_quality_verdict

    dq = next((r for r in rows if r["stage"] == "data_quality"), None)
    source = source_dir_path(config)
    if dq is None or dq["status"] not in (STATUS_OK, STATUS_PARTIAL) or source is None:
        return None
    path = data_quality_verdict(source / ANALYSIS_DIR_NAME)
    try:
        verdict = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(verdict, Mapping):
        return None
    coverage = verdict.get("coverage")
    coverage = coverage if isinstance(coverage, Mapping) else {}
    complete = coverage.get("complete")
    splits_without = [str(s) for s in verdict.get("splits_without_result") or []]
    # The base verdict of a split experiment keys the lost jobs by split; an
    # unsplit experiment's verdict carries them in its own coverage block.
    jobs = verdict.get("jobs_without_result")
    if not isinstance(jobs, Mapping):
        root_jobs = coverage.get("jobs_without_result")
        jobs = (
            {"root": root_jobs} if isinstance(root_jobs, Mapping) and root_jobs else {}
        )
    jobs_without = {
        str(sp): {str(j): str(why) for j, why in lost.items()}
        for sp, lost in jobs.items()
        if isinstance(lost, Mapping) and lost
    }
    trustworthy = verdict.get("trustworthy")
    trustworthy = None if trustworthy is None else bool(trustworthy)
    gaps = bool(splits_without or jobs_without or complete is False)
    # Advisory lines, said whatever the verdict: where the medium switched, what
    # the followed cells' growth did there, how each declared window
    # sits on the steady intervals, how many growth
    # windows hold a shared disturbance and which lineage tables
    # these checks could not read.
    from friendchip.runners._helpers.timeline import (
        disturbed_window_summaries,
        switch_cohort_summaries,
        switch_summary,
        window_summaries,
    )

    timeline: list[str] = []
    switch = verdict.get("medium_switch")
    if isinstance(switch, Mapping) and switch.get("evaluated"):
        timeline += [switch_summary(switch), *switch_cohort_summaries(switch)]
    steady = verdict.get("steady_state")
    if isinstance(steady, Mapping) and steady.get("evaluated"):
        timeline += window_summaries(steady)
    disturbed = verdict.get("shared_disturbance_windows")
    if isinstance(disturbed, Mapping):
        timeline += disturbed_window_summaries(disturbed)
    timeline += _unread_table_lines(config, verdict)
    return {
        "timeline": timeline,
        "trustworthy": trustworthy,
        "complete": None if complete is None else bool(complete),
        "splits_without_result": splits_without,
        "jobs_without_result": jobs_without,
        "predates_gate": bool(trustworthy and gaps),
        "verdict": str(path),
    }


def suspect_downstream(
    rows: list[dict[str, Any]], config: Mapping[str, Any] | None = None
) -> list[tuple[str, str]]:
    """Stages reporting success whose INPUT stage did not complete.

    Returns ``(stage, blocking_stage)`` pairs from `consumer_map` — a real
    consumer map, not pipeline order. This is the check that was missing on
    2026-08-06, when growth_radius_movies would have run on a radius stage the
    OOM killer had stopped, and nothing said so.

    A failed input whose run recorded that it wrote nothing (the row's
    ``wrote_nothing``, `_run_wrote_nothing`) is not named: an export refused for
    want of a raw file over TIFFs already on disk is a failed row of its own,
    never missing input. A failed verification always names its
    readers, over a fully resumed run too.

    Args:
        rows: The status rows of :func:`read_stage_reports` (``stage``,
            ``status``, ``updated_at``, …); not mutated.
        config: The experiment config, which turns on the conditional edges
            (`CONDITIONAL_CONSUMES`); `None` judges the static map alone.
    """
    by_stage = {r["stage"]: r for r in rows}
    out: list[tuple[str, str]] = []
    for stage, inputs in consumer_map(config).items():
        row = by_stage.get(stage)
        if row is None or row["status"] not in (STATUS_OK, STATUS_PARTIAL):
            continue
        for upstream in inputs:
            up = by_stage.get(upstream)
            if up is None or up["status"] not in (STATUS_NEVER_FINISHED, STATUS_FAILED):
                continue
            if up["status"] == STATUS_FAILED and up.get("wrote_nothing"):
                continue
            out.append((stage, upstream))
    return out


# Measured on a co-culture experiment, 2026-09-10; the IC50 quoted is
# (starveddrug, GFP, positive_only).
def stale_downstream(
    rows: list[dict[str, Any]], config: Mapping[str, Any] | None = None
) -> list[tuple[str, str]]:
    """Stages reporting success whose input stage has since finished again.

    :func:`suspect_downstream` asks whether an input stage failed. This asks whether it
    ran later, over the same map of consumers. After a partial re-run every stage can
    read ``ok`` while a table still comes from inputs that no longer exist.

    For reporting only. No runner may read this ([INV-21]), and it starts no re-run: the
    user decides what to recompute.

    An export is judged by the part the stage reads: a re-run that changed only the
    clock (``Tiff/_frame_times.json``) names the stages that read it, and one that
    changed only the frames names the stages that read those.

    A stage with no timestamp on either side gives no row, because nothing can be said
    about it.

    Args:
        rows: The status rows of :func:`read_stage_reports`; not mutated.
            ``outputs_changed_at`` is preferred over ``updated_at``, so a fully resumed
            re-run does not count.
        config: The experiment config, which turns on the conditional edges
            (`CONDITIONAL_CONSUMES`); `None` judges the static map alone.
    """
    by_stage = {r["stage"]: r for r in rows}
    out: list[tuple[str, str]] = []
    for stage, inputs in consumer_map(config).items():
        row = by_stage.get(stage)
        if row is None or row["status"] not in (STATUS_OK, STATUS_PARTIAL):
            continue
        # When it last RAN, not when its report was written: a `verify` rewrites
        # the report and rebuilds nothing.
        mine = str(row.get("ran_at") or row.get("updated_at") or "")
        if not mine:
            continue
        for upstream in inputs:
            up = by_stage.get(upstream)
            if up is None or up["status"] not in (STATUS_OK, STATUS_PARTIAL):
                continue
            # Stale against when the upstream's OUTPUTS last changed, not when it
            # last ran: a fully-resumed re-run changes nothing.
            # Of an export, the part this stage reads.
            theirs = _input_changed_at(stage, upstream, up)
            if theirs and theirs > mine:
                out.append((stage, upstream))
    return out


# Measured on the cluster tree for 20260813.
def report_hosts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Which machine wrote each stage's report, newest first.

    ``.friendchip/`` travels with a copy of an experiment, also with the webapp's "Work
    locally" copy-back. A stage can then read ``ok`` on a machine where it never ran,
    because its report came from another.

    This does not judge which reports are out of date. It says where each came from
    (``process.host``), so a reader can see that one experiment's reports come from two
    machines.

    Args:
        rows: The status rows of :func:`read_stage_reports`; not mutated. Stages with no
            report are skipped; a sharded stage contributes each of its ``hosts``.
    """
    here = socket.gethostname()
    by_host: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row["status"] == STATUS_MISSING:
            continue
        for host in row.get("hosts") or ([row["host"]] if row["host"] else []):
            entry = by_host.setdefault(
                host,
                {
                    "host": host,
                    "is_this_machine": host == here,
                    "stages": [],
                    "newest": "",
                },
            )
            entry["stages"].append(row["stage"])
            if row["updated_at"] > entry["newest"]:
                entry["newest"] = row["updated_at"]
    return sorted(by_host.values(), key=lambda e: e["newest"], reverse=True)


def producing_checkout(
    exp_dir: Path, stage: str, config: Mapping[str, Any] | None = None
) -> tuple[str | None, str | None, bool | None]:
    """``(version, commit, dirty)`` of the code that ran ``stage`` in ``exp_dir``.

    Read from the stage's reports. A config's ``friendchip_version`` names only the tool
    that last saved the config.

    The reports on record are read (`_reports_on_record`): the whole-stage report and
    every ``--positions`` shard written after it. A whole-stage report is left out once
    every selected position has been re-run since.

    Each value is the one every report agrees on. It is None when a report lacks it,
    names another or cannot be read, or when there is none, and the caller then falls
    back.

    For a provenance column only. It is not part of any fingerprint ([INV-21]), so a
    commit never changes `params_sha256`, `experiment_id` or a study's content hash.

    Args:
        exp_dir: The experiment directory being read; its ``.friendchip/reports/``
            (else the legacy location) is used, not the config's recorded
            ``source_directory``.
        stage: The stage whose report's ``process`` block is read
            (``growth_analysis``).
        config: The experiment's config, read only for ``positions.selected``. With None
            or no selection, the whole-stage report stays on record beside later shards.
    """
    # Located from the directory being ingested, not the config's recorded
    # source_directory, which is stale on a moved experiment; only the position
    # selection is taken from the config.
    located: dict[str, Any] = {"paths": {"source_directory": str(exp_dir)}}
    positions = config.get("positions") if config is not None else None
    if isinstance(positions, Mapping):
        located["positions"] = positions
    records = _reports_on_record(located, stage)
    if not records:
        return None, None, None

    def agreed(key: str, valid: Callable[[Any], bool]) -> Any:
        values = []
        for record in records:
            proc = record.get("process")
            value = proc.get(key) if isinstance(proc, Mapping) else None
            if not valid(value):
                return None
            values.append(value)
        return values[0] if all(v == values[0] for v in values) else None

    return (
        agreed("friendchip_version", lambda v: isinstance(v, str) and bool(v)),
        agreed("commit", lambda v: isinstance(v, str) and bool(v)),
        agreed("dirty", lambda v: isinstance(v, bool)),
    )


def report_checkouts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Which FriendChip checkout (Pixi manifest) wrote each stage's report,
    newest first, each with ``exists_here``: is that manifest a file on THIS
    machine, judged now.

    A staged copy carries its reports, so a recorded path may name another
    machine's disk: it is reported as absent, never used silently. More than
    one entry means the reports were not all written by the same code. A report
    older than the record names no manifest and is left out — no warning.

    Args:
        rows: The status rows of :func:`read_stage_reports` (``stage``,
            ``status``, ``updated_at``, …); not mutated. Each row's
            ``manifest``, ``friendchip_version`` and ``pixi_env`` are read.
    """
    by_manifest: dict[str, dict[str, Any]] = {}
    for row in rows:
        manifest = row.get("manifest") or ""
        if row["status"] == STATUS_MISSING or not manifest:
            continue
        entry = by_manifest.setdefault(
            manifest,
            {
                "manifest": manifest,
                "exists_here": Path(manifest).is_file(),
                "versions": [],
                "pixi_envs": [],
                "stages": [],
                "newest": "",
            },
        )
        entry["stages"].append(row["stage"])
        for key, field in (
            ("versions", "friendchip_version"),
            ("pixi_envs", "pixi_env"),
        ):
            value = row.get(field) or ""
            if value and value not in entry[key]:
                entry[key].append(value)
        if row["updated_at"] > entry["newest"]:
            entry["newest"] = row["updated_at"]
    return sorted(by_manifest.values(), key=lambda e: e["newest"], reverse=True)


#: The stages that keep a split whose record still matches its inputs and
#: settings, and the record each keeps per split. The two movie stages keep one
#: record per split folder, an entry per movie in it. The radius
#: sweep's is the record of what was drawn from it, the last a split is given.
SPLIT_RESUME_RECORDS: dict[str, str] = {
    "growth_time_analysis": "_job.json",
    "growth_radius_analysis": "_split_outputs_job.json",
    "growth_depth_analysis": "_job.json",
    "growth_significance": "_job.json",
    "single_cell_analysis": "_job.json",
    "interaction_model": "_job.json",
    "lineage_selection": "_job.json",
    "growth_movies": "_movies_manifest.json",
    "growth_radius_movies": "_movies_manifest.json",
}

#: How many kept results `friendchip status` names per stage.
_OTHER_CODE_SAMPLE = 3


def _split_record_folders(source: Path, stage: str) -> list[Path]:
    """The folders under ``source`` where ``stage`` may keep a split's record:
    its declared output root (``<scope>``, ``<R>`` and an optional ``[...]`` as
    any name) and each folder in it, never under ``Verifications/``."""
    from friendchip.io.splits import VERIFICATIONS_DIR_NAME
    from friendchip.stages.registry import STAGES

    head = STAGES[stage].output_root.replace("[<split>/]", "").strip("/")
    pattern = re.sub(r"<[^>]*>|\[[^\]]*\]", "*", head)
    pattern = re.sub(r"\*+", "*", pattern)
    found: list[Path] = []
    for root in sorted(p for p in source.glob(pattern) if p.is_dir()):
        if VERIFICATIONS_DIR_NAME in root.relative_to(source).parts:
            continue
        found.append(root)
        found += sorted(p for p in root.iterdir() if p.is_dir())
    return found


def _stamped_version(entry: Mapping[str, Any]) -> str | None:
    """The FriendChip version a record or a movie's entry names, or None when it
    names none (written before records named the code)."""
    stamp = entry.get(CODE_STAMP_KEY)
    version = stamp.get("friendchip_version") if isinstance(stamp, Mapping) else None
    return version if isinstance(version, str) and version else None


def splits_from_other_code(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Per stage, the kept results that another FriendChip version wrote.

    A stage keeps a split whose record matches its inputs and settings. The code version
    is not compared, so a fix reaches such a split only under ``--force``. Each record
    names the code that wrote it (`code_stamp`).

    A result is a split's record (``_job.json``) or, for the movie stages, one movie
    that record names. Results whose record names no version are counted too. A record
    of this version is not named, whatever its commit.

    For reporting only ([INV-21]). Returns
    ``[{stage, this_version, n, other_versions ({version: n}), unrecorded, sample}]``,
    without the stages that have nothing to name. ``sample`` holds the first
    `_OTHER_CODE_SAMPLE` results by path, relative to ``Growth_rates_analysis/``.

    Args:
        config: The experiment config; only its source directory is read.
    """
    from friendchip import __version__

    folder = source_directory(config)
    source = Path(folder).expanduser() if folder else None
    if source is None or not source.is_dir():
        return []
    analysis = source / "Growth_rates_analysis"
    out: list[dict[str, Any]] = []
    for stage, record_name in SPLIT_RESUME_RECORDS.items():
        found: list[tuple[str, str | None]] = []
        for here in _split_record_folders(source, stage):
            record = _read_report(here / record_name)
            if record is None or record.get("stage") != stage:
                continue
            where = (
                here.relative_to(analysis)
                if here.is_relative_to(analysis)
                else here.relative_to(source)
            ).as_posix()
            if record_name.endswith("_job.json"):
                found.append((where, _stamped_version(record)))
                continue
            items = record.get("items")
            items = items if isinstance(items, Mapping) else {}
            found += [
                (f"{where}/{name}", _stamped_version(entry))
                for name, entry in items.items()
                if isinstance(entry, Mapping) and (here / str(name)).is_file()
            ]
        other = sorted(
            ((where, version) for where, version in found if version != __version__),
            key=lambda pair: pair[0],
        )
        if not other:
            continue
        versions: dict[str, int] = {}
        for _where, version in other:
            if version is not None:
                versions[version] = versions.get(version, 0) + 1
        out.append(
            {
                "stage": stage,
                "this_version": __version__,
                "n": len(other),
                "other_versions": dict(sorted(versions.items())),
                "unrecorded": sum(version is None for _where, version in other),
                "sample": [where for where, _version in other[:_OTHER_CODE_SAMPLE]],
            }
        )
    return out
