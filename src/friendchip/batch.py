"""``friendchip batch`` — run one stage (or the pipeline) over many experiments, one at a time.

A campaign is N experiments × the same command, and the two things that go
wrong are both about *sequencing*: starting the next experiment before the
current one has finished, and carrying on after one has failed. Both were
paid for on 2026-08-30 by an ad-hoc shell loop: it read a stage report's
first write (``"Stage started."``, ``return_code: null``) as completion and
launched seven exports at once on the share; then a ``+`` in a path broke its
regex liveness check and it did it again. This module replaces that loop with
the two facts FriendChip already records:

* **Done** is the stage's row as :func:`stage_status` folds it (``friendchip
  status``'s row: the whole-stage report with the ``--positions`` shards
  written after it), read *after* the command returns;
  ``ok``/``partial`` proceed (``partial`` is done here, though ``status`` exits
  1 on it), anything else is a failure. A row of shards alone is done only
  when it reads ``ok`` over a known selection: with no whole-stage report its
  ``partial`` is a run over some positions, and with no selection it counts
  only the positions it saw. A whole-stage ``ok`` stands beside a newer shard
  that a run on another host left unfinished, with a warning naming the host. Never the process exit code alone, and never the file's mtime.
* **Already running** is a live process holding ``--config <this config>``,
  matched **literally** (paths carry ``+`` and spaces). The batch waits for
  it rather than starting a second one.

Sequential by design: bio2tiff is bound by the share's per-file latency and the
GPU stages by RAM, so a second experiment in flight makes both slower, not
faster (never run two heavy things at once). Stops at the first
experiment that fails unless told to continue; skips one whose stage already
reads ``ok`` so an interrupted batch is re-run with the same command; retries
a failed stage once by default, because bio2tiff is resume-safe and a killed
run's two missing frames are refilled in a minute. Runs each experiment in a
subprocess through ``pixi run -e <env>`` from the stage→env map that generates
``run_pipeline.sh``, so a GPU stage lands in its own environment.

``--study-sync <studies-root>`` makes the thing that changed the data refresh
what reads it: after the last experiment it runs ``study sync
--apply`` and rebuilds ``aggregate --study`` / ``growth-database --study`` for
every study holding an experiment that checked out — but only an output
``study status`` does not already call current, so a re-run of a finished
batch rebuilds nothing and a stopped one still refreshes what it finished.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from friendchip.config.store import (
    DEFAULT_CONFIG_FILENAME,
    PIPELINE_STAGE_ORDER,
    load_config,
)
from friendchip.stages.registry import ALIASES, STAGES, normalize_stage_name
from friendchip.stages.reports import (
    STATUS_OK,
    STATUS_PARTIAL,
    current_run_scope,
    stage_status,
)

__all__ = [
    "BatchOutcome",
    "Experiment",
    "PIPELINE",
    "array_task_refusal",
    "batch_targets",
    "live_process_for",
    "read_experiment_list",
    "refresh_studies",
    "run_batch",
    "stage_plan",
]

PIPELINE = "pipeline"
# Each stage's pixi env comes from the stage registry (one place, held equal to
# PIPELINE_STAGE_ORDER by a test). `movies` is a side tool with a command of its
# own rather than a registered stage, so it is named here.
_STAGE_ENV: dict[str, str] = {name: d.env for name, d in STAGES.items()}
_STAGE_ENV["movies"] = "bioio"


def batch_targets() -> list[str]:
    """Every word `stage_plan` accepts: each stage, each alias, ``pipeline``.

    What shell completion offers after ``friendchip batch``.
    """
    return [*_STAGE_ENV, *ALIASES, PIPELINE]


@dataclass(frozen=True)
class Experiment:
    label: str
    source_dir: Path

    @property
    def config_path(self) -> Path:
        return self.source_dir / DEFAULT_CONFIG_FILENAME


def read_experiment_list(path: str | Path) -> list[Experiment]:
    """One experiment per line: ``<path>`` or ``<label>\\t<path>`` (last field is the path).

    Blank lines and ``#`` comments are ignored. The label defaults to the
    directory name. Missing directories are an error here, not at run time —
    a list with a typo must fail before the first hour of work, not after it.

    Args:
        path: The experiment-list text file (``~`` is expanded). Each listed
            directory must exist and hold a ``friendchip_config.json``; any that
            does not, or a list naming no experiment, raises ``ValueError``.
    """
    experiments: list[Experiment] = []
    problems: list[str] = []
    for raw in Path(path).expanduser().read_text(encoding="utf-8").splitlines():
        line = raw.rstrip("\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split("\t")
        source = Path(fields[-1].strip()).expanduser()
        label = fields[0].strip() if len(fields) > 1 and fields[0].strip() else source.name
        if not source.is_dir():
            problems.append(f"{label}: not a directory: {source}")
            continue
        if not (source / DEFAULT_CONFIG_FILENAME).is_file():
            problems.append(f"{label}: no {DEFAULT_CONFIG_FILENAME} in {source}")
            continue
        experiments.append(Experiment(label=label, source_dir=source))
    if problems:
        raise ValueError("Experiment list has problems:\n  " + "\n  ".join(problems))
    if not experiments:
        raise ValueError(f"No experiments listed in {path}")
    return experiments


#: The two stages `--skip-movies` drops from a `pipeline` plan. They are the
#: slowest of the analysis chain and produce nothing a number depends on,
#: so a campaign that wants every experiment's tables first runs without them and
#: renders afterwards with `friendchip batch growth_movies` / `growth_radius_movies`.
MOVIE_STAGES: tuple[str, ...] = ("growth_movies", "growth_radius_movies")


def stage_plan(what: str, *, skip_movies: bool = False) -> list[tuple[str, str]]:
    """``[(env, stage), …]`` for one stage, or every stage for ``pipeline``.

    ``pipeline`` keeps the ``run_pipeline.sh`` order.

    Args:
        what: A registered stage name or one of its aliases (``segment``,
            ``track``), ``movies``, or ``pipeline`` for every pipeline stage in
            order; anything else raises ``ValueError``.
        skip_movies: With ``pipeline``, leave out the two movie stages
            (``growth_movies``, ``growth_radius_movies``). Ignored for a single
            stage.
    """
    if what == PIPELINE:
        plan = list(PIPELINE_STAGE_ORDER)
        if skip_movies:
            plan = [(env, stage) for env, stage in plan if stage not in MOVIE_STAGES]
        return plan
    # An alias plans its registered stage, so the command run and the report
    # read are the stage's.
    stage = normalize_stage_name(what)
    env = _STAGE_ENV.get(stage)
    if env is None:
        known = ", ".join(sorted(_STAGE_ENV))
        raise ValueError(f"Unknown stage {what!r}; expected one of {known}, or {PIPELINE}")
    return [(env, stage)]


def stage_argv(env: str, stage: str, config_path: Path, manifest: Path | None) -> list[str]:
    argv = ["pixi", "run"]
    if manifest is not None:
        argv += ["--manifest-path", str(manifest)]
    argv += ["-e", env, "friendchip", stage, "--config", str(config_path)]
    return argv


def _config_values(argv: list[str]) -> list[str]:
    """Every ``--config <p>`` / ``--config=<p>`` value in a command line."""
    out: list[str] = []
    for i, tok in enumerate(argv):
        if tok == "--config" and i + 1 < len(argv):
            out.append(argv[i + 1])
        elif tok.startswith("--config="):
            out.append(tok[len("--config=") :])
    return out


#: Subcommands whose process is never "a run holding the config": `batch` only drives
#: runs (each child is its own process), `cleanup` writes nothing a sweep could mistake
#: for an orphan, and `notify` only talks to a chat service. A `notify send --watch`
#: tab holds `--config` for hours; counting it would park every batch on that
#: experiment behind it.
_NOT_A_RUN = frozenset({"batch", "cleanup", "notify"})


def _subcommand(argv: list[str]) -> str | None:
    """The token after the ``friendchip`` executable, wherever the launcher put it.

    ``friendchip batch …`` has it at index 1, ``pixi run -e bioio friendchip batch …``
    at index 5, so a fixed window cannot tell them apart.
    """
    for i, tok in enumerate(argv[:-1]):
        if os.path.basename(tok) == "friendchip":
            return argv[i + 1]
    return None


def _ancestor_pids(pid: int) -> set[int]:
    """``pid`` and every ancestor up to 1, from ``/proc/<pid>/status``'s PPid.

    A caller's own ``pixi run`` parent carries ``friendchip … --config X`` in its
    command line and is not a run holding the config from outside. Stops at the first
    read error rather than guess.
    """
    seen: set[int] = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        try:
            text = Path(f"/proc/{pid}/status").read_text(errors="replace")
        except OSError:
            break
        ppid = next(
            (int(line.split()[1]) for line in text.splitlines()
             if line.startswith("PPid:") and len(line.split()) > 1),
            0,
        )
        pid = ppid
    return seen


def live_process_for(config_path: Path) -> int | None:
    """Pid of a ``friendchip`` process holding ``--config <config_path>``, else None.

    Literal match over ``/proc`` command lines — ``pgrep -f`` takes a regex, and the
    ``+`` in a folder name such as ``StrainA+StrainB`` is a quantifier there, which is
    how a liveness check that "worked" on every test path never matched a real one. A
    relative ``--config`` value is resolved against THAT process's cwd
    (``/proc/<pid>/cwd``), so a run started as
    ``cd <experiment>; friendchip … --config friendchip_config.json``
    is found from any directory; where the cwd cannot be read (another user's
    process) only the literal value is compared. Linux only; elsewhere nothing can
    be said and None is returned.

    Args:
        config_path: The experiment's config file. Matched both literally and by
            its resolved real path; the calling process and its ancestors are
            never matched, nor is a ``friendchip batch``, ``cleanup`` or
            ``notify`` process (none of them is a run).
    """
    proc = Path("/proc")
    if not proc.is_dir():
        return None
    wanted = os.path.realpath(config_path)
    literal = str(config_path)
    mine = _ancestor_pids(os.getpid())
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) in mine:
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        if "friendchip" not in cmd or "--config" not in cmd:
            continue
        argv = cmd.split("\0")
        if _subcommand(argv) in _NOT_A_RUN:
            continue
        cwd: str | None = None
        for value in _config_values(argv):
            if value == literal:
                return int(entry.name)
            if os.path.isabs(value):
                candidate = value
            else:
                if cwd is None:
                    try:
                        cwd = os.readlink(entry / "cwd")
                    except OSError:
                        cwd = ""
                if not cwd:
                    continue
                candidate = os.path.join(cwd, value)
            if os.path.realpath(candidate) == wanted:
                return int(entry.name)
    return None


@dataclass
class BatchOutcome:
    """What happened, per (experiment, stage) — the record the summary prints from."""

    label: str
    stage: str
    result: str  # skipped | ok | partial | failed | waited-then-ok | stopped
    status: str = ""
    message: str = ""
    minutes: float = 0.0
    attempts: int = 0


@dataclass
class _Log:
    path: Path | None
    lines: list[str] = field(default_factory=list)

    def __call__(self, text: str) -> None:
        stamp = datetime.now(UTC).isoformat(timespec="seconds")
        line = f"{stamp} {text}"
        self.lines.append(line)
        print(line, flush=True)
        if self.path is not None:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")


def _find_manifest() -> Path | None:
    from friendchip.config.store import _find_pixi_manifest

    found = _find_pixi_manifest()
    return Path(found) if found else None


def run_batch(
    experiments: Sequence[Experiment],
    what: str,
    *,
    manifest: Path | None = None,
    retries: int = 1,
    stop_on_error: bool = True,
    dry_run: bool = False,
    force: bool = False,
    log_path: Path | None = None,
    skip_movies: bool = False,
    study_root: Path | None = None,
    study_instruments: Sequence[str] | None = None,
    runner: Callable[[list[str], Path], int] | None = None,
    is_live: Callable[[Path], int | None] = live_process_for,
    sleep: Callable[[float], None] = time.sleep,
    poll_s: float = 30.0,
) -> tuple[int, list[BatchOutcome]]:
    """Run *what* over *experiments* in order; return (exit code, outcomes).

    ``runner(argv, cwd)`` executes one stage and returns its exit code — the
    default is ``subprocess.run``; tests inject one that writes a report.
    Exit code 0 when every stage of every experiment ended ``ok``/``partial``
    (or was skipped for already being so) and, with ``study_root``, every study
    refresh landed; 1 otherwise.

    Args:
        experiments: The experiments to run, in order (see
            ``read_experiment_list``).
        what: A stage name or ``pipeline`` (see ``stage_plan``).
        manifest: The ``pixi.toml`` passed to every ``pixi run`` as
            ``--manifest-path``; None looks up this checkout's manifest (not on a
            dry run).
        retries: How many extra attempts a failed stage gets (``1`` = up to two
            attempts).
        stop_on_error: Stop the whole batch at the first failed stage; when
            False, skip that experiment's later stages and go on to the next.
        dry_run: Log the command each stage would run and run no stage; the
            reports are still read, so a stage already ``ok`` is still skipped.
        force: Re-run a stage whose report is already ``ok``.
        log_path: A file every log line is appended to as well as printed; None
            prints only.
        skip_movies: Leave the movie stages out of ``pipeline``.
        study_root: A studies root; when set, the registries are synced at the
            end and, in each study holding an experiment whose every stage ended ok
            or partial, the outputs ``study status`` does not call current are
            rebuilt (see ``refresh_studies``). None refreshes nothing.
        study_instruments: The instrument roots ``study sync`` scans; None reads
            them from the registries under ``study_root``.
        runner: ``runner(argv, cwd)`` runs one command and returns its exit code;
            None uses ``subprocess.run``.
        is_live: Returns the pid of a run already holding a config, else None.
            When one is found the batch waits for it to exit, then skips the stage
            if its report now reads ok or partial, and runs it otherwise.
        sleep: Called with ``poll_s`` while waiting on a live run.
        poll_s: Seconds between liveness checks while waiting.
    """
    log = _Log(log_path)
    plan = stage_plan(what, skip_movies=skip_movies)
    if manifest is None and not dry_run:
        manifest = _find_manifest()
    if runner is None:
        def runner(argv: list[str], cwd: Path) -> int:  # pragma: no cover - real subprocess
            return subprocess.run(argv, cwd=str(cwd), check=False).returncode

    outcomes: list[BatchOutcome] = []
    stages_text = " → ".join(stage for _env, stage in plan)
    log(f"ARMED {what}: {len(experiments)} experiment(s), stage(s) {stages_text}"
        f"{' [DRY RUN]' if dry_run else ''}")
    failed = False
    # Experiments whose every planned stage ended ok/partial (run or skipped):
    # the ones a study refresh may speak for. One that failed part-way has not
    # "checked out", so its studies are not rebuilt on its account.
    checked_out: list[Experiment] = []

    def _finish(code: int) -> tuple[int, list[BatchOutcome]]:
        if study_root is not None and not refresh_studies(
            study_root,
            checked_out,
            instruments=study_instruments,
            manifest=manifest,
            dry_run=dry_run,
            runner=runner,
            log=log,
            outcomes=outcomes,
        ):
            code = 1
        _summary(log, outcomes)
        return code, outcomes

    for exp in experiments:
        cfg_path = exp.config_path
        try:
            config = load_config(cfg_path)
        except (OSError, ValueError) as exc:
            log(f"STOP  {exp.label}: cannot read {cfg_path}: {exc}")
            outcomes.append(BatchOutcome(exp.label, "-", "stopped", message=str(exc)))
            failed = True
            if stop_on_error:
                break
            continue
        for env, stage in plan:
            row = _stage_row(config, stage)
            if row["status"] == STATUS_OK and row["coverage_known"] and not force:
                _warn_unfinished_elsewhere(log, exp, stage, row)
                log(f"SKIP  {exp.label} {stage} — already ok ({row['updated_at'][:19]})")
                outcomes.append(BatchOutcome(exp.label, stage, "skipped", row["status"], row["message"]))
                continue
            argv = stage_argv(env, stage, cfg_path, manifest)
            if dry_run:
                log(f"WOULD {exp.label} {stage}: {shlex.join(argv)}")
                outcomes.append(BatchOutcome(exp.label, stage, "dry-run", row["status"]))
                continue
            waited = False
            pid = is_live(cfg_path)
            if pid is not None:
                log(f"WAIT  {exp.label} {stage} — a friendchip run already holds this config (pid {pid})")
                waited = True
                while is_live(cfg_path) is not None:
                    sleep(poll_s)
                row = _stage_row(config, stage)
                log(f"ENDED {exp.label} {stage} — {row['status']}: {row['message'][:120]}")
                if _reads_done(row):
                    _warn_unfinished_elsewhere(log, exp, stage, row)
                    outcomes.append(BatchOutcome(exp.label, stage, "waited-then-ok", row["status"], row["message"]))
                    continue
            attempts = 0
            t0 = time.monotonic()
            while True:
                attempts += 1
                verb = "RETRY" if attempts > 1 else "START"
                log(f"{verb} {exp.label} {stage}: {shlex.join(argv)}")
                # The record as it stands BEFORE this attempt. A stage report is
                # the only evidence batch has, and an attempt that dies before
                # `write_stage_checkpoint(started)` — a pixi or CLI startup
                # failure, a bad env — leaves the PREVIOUS attempt's report in
                # place. Reading it back then says ok, batch advances, and later
                # stages run on stale data. `--force` over a verified
                # report and a prior `partial` (which :253 does not skip) both
                # reach this path. Comparing the record's identity across the
                # attempt needs no clock and no filesystem mtime, which matters
                # because the reports can live on the share.
                before = _report_identity(row)
                rc = runner(argv, exp.source_dir)
                row = _stage_row(config, stage)
                fresh = _report_identity(row) != before
                if fresh and _reads_done(row):
                    if rc != 0:
                        # Not fatal — the report is this attempt's and says the
                        # work landed — but the disagreement is worth the line.
                        log(f"NOTE  {exp.label} {stage} — report says "
                            f"{row['status']} but the process exited rc={rc}")
                    break
                if not fresh:
                    log(f"FAIL  {exp.label} {stage} — process rc={rc} and NO report "
                        f"for this attempt; the {row['status']} record predates it "
                        f"({row['updated_at'][:19]})")
                else:
                    log(f"FAIL  {exp.label} {stage} — process rc={rc}, report "
                        f"{row['status']}: {row['message'][:160]}")
                if attempts > retries:
                    break
            minutes = (time.monotonic() - t0) / 60.0
            if fresh and _reads_done(row):
                _warn_unfinished_elsewhere(log, exp, stage, row)
                mark = "DONE " if row["status"] == STATUS_OK else "PART "
                log(f"{mark} {exp.label} {stage} in {minutes:.0f} min — {row['message'][:160]}")
                outcomes.append(BatchOutcome(
                    exp.label, stage, "waited-then-ok" if waited else row["status"],
                    row["status"], row["message"], minutes, attempts,
                ))
                continue
            outcomes.append(BatchOutcome(exp.label, stage, "failed", row["status"], row["message"], minutes, attempts))
            failed = True
            if stop_on_error:
                log(f"STOP  after {exp.label} {stage} — fix it and re-run the same batch command; "
                    "finished experiments are skipped")
                return _finish(1)
            log(f"NEXT  continuing past {exp.label} {stage} (--continue-on-error)")
            break  # this experiment's later stages need this one's output
        else:
            checked_out.append(exp)
            _send_queued_movies(exp, config, manifest, runner, log, dry_run=dry_run)
    log("FINISHED" + (" with failures" if failed else ""))
    return _finish(1 if failed else 0)


def notify_send_argv(config_path: Path, manifest: Path | None) -> list[str]:
    argv = ["pixi", "run"]
    if manifest is not None:
        argv += ["--manifest-path", str(manifest)]
    return argv + ["-e", "bioio", "friendchip", "notify", "send", "--config", str(config_path)]


def _send_queued_movies(
    exp: Experiment,
    config: Mapping[str, Any],
    manifest: Path | None,
    runner: Callable[[list[str], Path], int],
    log: Callable[[str], None],
    *,
    dry_run: bool,
) -> None:
    """Send the movies an experiment queued for Telegram, before the next one starts.

    Only when its outbox holds something, so a batch of stages that queue nothing
    runs exactly as before. A send that fails is a NOTE, never a batch failure:
    the movies stay queued and the next `notify send` retries them.
    """
    from friendchip.notify import outbox

    n = outbox.pending_count(config)
    if not n:
        return
    argv = notify_send_argv(exp.config_path, manifest)
    if dry_run:
        log(f"WOULD {exp.label} notify send ({n} queued movie(s)): {shlex.join(argv)}")
        return
    log(f"SEND  {exp.label} notify send: {n} queued movie(s)")
    rc = runner(argv, exp.source_dir)
    if rc != 0:
        log(f"NOTE  {exp.label} notify send rc={rc}; "
            f"{outbox.pending_count(config)} movie(s) still queued, "
            "retried by the next `friendchip notify send`")


# ---------------------------------------------------------------------------
# --study-sync: refresh the studies an experiment belongs to
# ---------------------------------------------------------------------------

#: (manifest output name, CLI subcommand) per study output, in build order.
_STUDY_OUTPUTS: tuple[tuple[str, str], ...] = (
    ("unified_growth_data.csv", "aggregate"),
    ("growth_database.duckdb", "growth-database"),
)


def study_argv(command: str, study_dir: Path, manifest: Path | None) -> list[str]:
    argv = ["pixi", "run"]
    if manifest is not None:
        argv += ["--manifest-path", str(manifest)]
    return argv + ["-e", "bioio", "friendchip", command, "--study", str(study_dir)]


def _registry_instruments(study_dirs: Iterable[Path]) -> list[str]:
    """The instrument roots the registries already point at.

    An include is ``<instrument root>/<pair>/*`` when sync wrote it and
    ``<instrument root>/<pair>/<date>`` when a split arm enumerated it, so its
    grandparent is the root either way. A pair on a microscope no registry names
    yet is not found this way — pass ``--study-instruments`` for that.
    """
    from friendchip.study import load_study

    roots: set[str] = set()
    for d in study_dirs:
        for inc in load_study(d).include:
            roots.add(str(Path(inc).parent.parent))
    return sorted(roots)


def _written(study_dir: Path, output: str) -> str:
    from friendchip.study import load_manifest

    entry = (load_manifest(study_dir).get("outputs") or {}).get(output)
    return str(entry.get("written") or "") if isinstance(entry, Mapping) else ""


def refresh_studies(
    studies_root: Path,
    experiments: Sequence[Experiment],
    *,
    instruments: Sequence[str] | None,
    manifest: Path | None,
    dry_run: bool,
    runner: Callable[[list[str], Path], int],
    log: Callable[[str], None],
    outcomes: list[BatchOutcome],
) -> bool:
    """Sync the registries under *studies_root*, then rebuild what went stale.

    A study is refreshed when one of *experiments* is a member of it, and an
    output only when ``study status`` does not call it current — so the answer
    comes from the manifest and the files on disk, never from what this batch
    remembers doing. The root's own registry is the corpus study, which is
    database-only (its members bind different factors by design); any study
    whose members disagree is database-only for the same reason, and says so.
    A rebuild counts only when its manifest entry was rewritten by this attempt.
    Returns False when any refresh failed.

    Args:
        studies_root: The directory holding the study registries (its own
            registry, when present, is the corpus study).
        experiments: The experiments whose every stage ended ok or partial; only
            studies with one of them as a member are rebuilt.
        instruments: The instrument roots ``study sync`` scans; None (or empty)
            reads them from the existing registries' includes.
        manifest: The ``pixi.toml`` passed to each rebuild's ``pixi run``, or
            None for none.
        dry_run: Sync without writing and log the rebuild commands instead of
            running them.
        runner: ``runner(argv, cwd)`` runs one rebuild and returns its exit code.
        log: Called with each log line.
        outcomes: The batch's outcome list; one entry per sync failure, skip and
            rebuild is appended (mutated in place).
    """
    from friendchip.study import (
        _registry_dirs,
        axis_disagreement,
        load_study,
        study_members,
        study_path,
        study_status,
        sync_studies,
    )

    root = Path(studies_root).expanduser().resolve()
    if not root.is_dir():
        log(f"STUDY FAIL {root}: studies root is not a directory")
        outcomes.append(BatchOutcome("studies", "study sync", "failed", message=str(root)))
        return False

    def _study_dirs() -> list[Path]:
        dirs = list(_registry_dirs(root))
        return [*dirs, root] if study_path(root).is_file() else dirs

    globs = list(instruments or _registry_instruments(_study_dirs()))
    if not globs:
        log(f"STUDY FAIL {root}: no registry under it names an instrument root; "
            "pass --study-instruments")
        outcomes.append(BatchOutcome("studies", "study sync", "failed"))
        return False
    try:
        report = sync_studies(root, globs, apply=not dry_run)
    except (OSError, ValueError) as exc:
        log(f"STUDY FAIL sync {root}: {exc}")
        outcomes.append(BatchOutcome("studies", "study sync", "failed", message=str(exc)))
        return False
    log(f"SYNC  {root}{' [DRY RUN]' if dry_run else ''}: "
        f"{len(report.created)} created, {len(report.updated)} updated, "
        f"{len(report.unchanged)} unchanged (instruments: {', '.join(globs)})")
    for dirs in report.members_removed.values():
        for d in dirs:
            log(f"      member VANISHED since last sync: {d}")
    for by_dir in report.members_excluded.values():
        for d, reason in by_dir.items():
            log(f"      member now EXCLUDED ({reason}): {d}")
    if report.sources_incomplete:
        # Membership is read from the include globs, so a rebuild now would
        # quietly drop every member on the unreadable root.
        log("STUDY SKIP rebuilds — a source could not be listed "
            f"({', '.join(report.unreadable_roots)}); an output built now would "
            "silently lose its members there")
        outcomes.append(BatchOutcome("studies", "study rebuild", "failed",
                                     message="source unreadable"))
        return False

    touched = {e.source_dir.expanduser().resolve() for e in experiments}
    ok = True
    for sdir in _study_dirs():
        members = study_members(load_study(sdir))
        if not touched & {Path(m.experiment_dir).resolve() for m in members}:
            continue
        name = sdir.name
        if not any(m.analysis_root for m in members):
            log(f"STUDY {name}: no member analysed yet — nothing to build")
            continue
        # Decided once, before the dry-run branch, so a dry run names exactly
        # the commands a real run would issue.
        no_aggregate = (
            "the corpus study is database-only" if sdir == root
            else "its members bind different grouping factors, which aggregate refuses"
            if axis_disagreement(members) else ""
        )
        verdicts: dict[str, str] = {}
        if not dry_run:
            verdicts = {o.output: o.verdict for o in study_status(sdir).outputs}
        for output, command in _STUDY_OUTPUTS:
            if command == "aggregate" and no_aggregate:
                log(f"STUDY {name} {command}: skipped — {no_aggregate}")
                continue
            if dry_run:
                log(f"WOULD {name} {command} (if not current): "
                    f"{shlex.join(study_argv(command, sdir, manifest))}")
                continue
            verdict = verdicts.get(output, "absent")
            if verdict == "current":
                log(f"STUDY {name} {command}: current — nothing to rebuild")
                outcomes.append(BatchOutcome(name, command, "skipped", verdict))
                continue
            argv = study_argv(command, sdir, manifest)
            before = _written(sdir, output)
            log(f"START {name} {command} ({verdict}): {shlex.join(argv)}")
            t0 = time.monotonic()
            rc = runner(argv, sdir)
            minutes = (time.monotonic() - t0) / 60.0
            after = _written(sdir, output)
            if rc == 0 and after and after != before:
                log(f"DONE  {name} {command} in {minutes:.0f} min")
                outcomes.append(BatchOutcome(name, command, "ok", "rebuilt",
                                             minutes=minutes, attempts=1))
                continue
            log(f"FAIL  {name} {command} — process rc={rc}"
                + ("" if after != before else "; its manifest entry was not rewritten"))
            outcomes.append(BatchOutcome(name, command, "failed", verdict,
                                         minutes=minutes, attempts=1))
            ok = False
    return ok


def _stage_row(config: Mapping[str, Any], stage: str) -> dict[str, Any]:
    """The :func:`stage_status` row batch acts on.

    It is the whole-stage report's own row where that reads ``ok`` and all that
    stands against it is a newer shard a run on another host left unfinished:
    ``friendchip status`` reads ``unknown`` there, and whether that run still
    goes cannot be told from this host, so the ``ok`` is trusted and the stage is
    not started again here (user decision 2026-12-11). The row's
    ``unfinished_elsewhere`` names the hosts, for the warning. Taking the whole
    report's row, not only its status, keeps `_report_identity` on the report an
    attempt of this batch writes, never on the other host's.
    """
    row = stage_status(config, stage)
    if not row["unfinished_elsewhere"]:
        return row
    keep = ("unfinished_elsewhere", "whole_report", "coverage_known")
    return {**row["whole_row"], **{key: row[key] for key in keep}}


def _warn_unfinished_elsewhere(
    log: Callable[[str], None], exp: Experiment, stage: str, row: Mapping[str, Any]
) -> None:
    """Name the other hosts a trusted whole-stage ``ok`` was trusted past."""
    hosts = row["unfinished_elsewhere"]
    if hosts:
        log(f"NOTE  {exp.label} {stage} — a newer run over part of the stage on "
            f"{', '.join(hosts)} never wrote a result; trusting the whole-stage ok "
            f"({row['updated_at'][:19]}). Check there whether it still runs or was "
            "killed")


def _reads_done(row: Mapping[str, Any]) -> bool:
    """Does this :func:`_stage_row` row say the stage is done?

    ``ok`` over every position (a whole-stage report on record, or a known
    selection), or ``partial`` with a whole-stage report on record. A row of
    ``--positions`` shards alone that reads ``partial`` is a run over some
    positions, and one with no selection reads ``ok`` over the positions it saw:
    neither is the stage done, and both are what reading the whole-stage report
    alone called ``not run``.
    """
    if row["status"] == STATUS_OK:
        return bool(row.get("coverage_known"))
    return row["status"] == STATUS_PARTIAL and bool(row.get("whole_report"))


def _report_identity(row: Mapping[str, Any]) -> tuple[Any, ...]:
    """A stage report's identity, for "is this the record MY attempt wrote?".

    Compared across an attempt rather than timed: a fresh report differs from the
    one that preceded it, and an attempt that wrote nothing leaves it untouched.
    No clock and no mtime, because the reports can sit on the share where neither
    is trustworthy, and because the failure this guards against (a startup crash
    before the "started" record) writes nothing at all — so any change is proof
    the stage ran, and no change is proof it did not.
    """
    return (
        row.get("updated_at"),
        row.get("status"),
        row.get("return_code"),
        row.get("checkpoint"),
        row.get("message"),
    )


def _summary(log: _Log, outcomes: Iterable[BatchOutcome]) -> None:
    rows = list(outcomes)
    if not rows:
        return
    width = max(len(o.label) for o in rows)
    for o in rows:
        extra = f" {o.minutes:.0f} min" if o.minutes else ""
        tries = f" ×{o.attempts}" if o.attempts > 1 else ""
        log(f"  {o.label:<{width}}  {o.stage:<24} {o.result:<15}{extra}{tries}")


def array_task_refusal() -> str | None:
    """Why a batch cannot start in this process, or None when it can.

    Inside a SLURM array task every stage the batch launches inherits the task id
    and writes its report as that task's shard, never as the whole-stage report:
    the batch takes a row of shards alone as done only when it reads ``ok`` over
    a known selection, so a stage that succeeded can read as a
    failure. The test is the one the report writer applies
    (``current_run_scope``).
    """
    task_id = (current_run_scope() or {}).get("array_task_id")
    if task_id is None:
        return None
    return (
        f"`friendchip batch` does not run inside a SLURM array task "
        f"(SLURM_ARRAY_TASK_ID={task_id}): each stage it launched would write its "
        "report as this task's shard, not as the whole-stage report, so a stage "
        "could be logged as FAIL although it succeeded. Run the batch from a "
        "non-array job (or a login shell), or run `friendchip <stage>` directly "
        "in the array task."
    )


def main_batch(args: Any) -> int:
    """CLI entry — argparse namespace in, exit code out."""
    refusal = array_task_refusal()
    if refusal is not None:
        print(f"error: {refusal}", file=sys.stderr)
        return 1
    try:
        experiments = read_experiment_list(args.list)
        plan = stage_plan(args.what, skip_movies=bool(getattr(args, "skip_movies", False)))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    del plan
    code, _outcomes = run_batch(
        experiments,
        args.what,
        manifest=Path(args.manifest).expanduser() if getattr(args, "manifest", None) else None,
        retries=int(args.retries),
        stop_on_error=not bool(args.continue_on_error),
        dry_run=bool(args.dry_run),
        force=bool(args.rerun_ok),
        log_path=Path(args.log).expanduser() if getattr(args, "log", None) else None,
        skip_movies=bool(getattr(args, "skip_movies", False)),
        study_root=Path(args.study_sync).expanduser() if getattr(args, "study_sync", None) else None,
        study_instruments=getattr(args, "study_instruments", None) or None,
    )
    return code
