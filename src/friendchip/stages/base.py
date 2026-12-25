from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

# A stage progress sink: receives human-readable status strings. Defined here (not
# imported from runners._helpers) to keep stages independent of runners — runners
# may import this, never the reverse.
ProgressCallback = Callable[[str], None]


@dataclass(frozen=True)
class ConfigIssue:
    """One reason a stage cannot run with this config, and the key it concerns."""

    stage: str
    message: str
    severity: str = "error"
    path: str = ""


@dataclass(frozen=True)
class ResumePreview:
    """What a re-run of one stage would SKIP and what it would REDO.

    Answered by asking the runner's own resume decision about each job it would
    dispatch — never by re-deriving a job list beside it. A preview that can
    disagree with the real decision is the "status record that lies" class this
    repo has been bitten by four times (a status record must be derived from, or
    validated against, the artifact it describes): a count that
    is confidently wrong is worse than no count, because the user acts on it.

    ``unknown`` is not an error and not zero. A stage may be unable to answer for
    some jobs — inputs not present yet, an upstream stage not run — and saying so
    is the whole point of separating it from ``redo``.
    """

    stage: str
    skip: int = 0
    redo: int = 0
    unknown: int = 0
    #: A few human-readable reasons from the redo side, for the user to read.
    #: Sampled, not exhaustive: this is a summary line, not a log.
    reasons: tuple[str, ...] = ()
    #: Set when no count could be produced at all, saying WHY. A preview that
    #: silently reports 0/0 for an experiment it could not read is the same lie.
    note: str = ""
    #: Caveats that qualify a count WITHOUT invalidating it — a skip that rests
    #: on weaker evidence than a fresh one would. Separate from ``note``, which
    #: means "no count at all": putting a caveat there suppresses the numbers,
    #: which is the opposite of saying more (measured 2026-09-19 on lineage's
    #: legacy-record caveat, which hid a perfectly good 180/180).
    caveats: tuple[str, ...] = ()

    @property
    def total(self) -> int:
        return self.skip + self.redo + self.unknown


def not_counted_note(cost: str) -> str:
    """The `ResumePreview.note` of a count left out until ``plan --count-all``.

    One wording for every gated count: a stage gated whole (its
    ``PREVIEW_IS_EXPENSIVE``) and a preview that finds, on this experiment, that
    its count would read data rather than walk directories.

    Args:
        cost: What counting would read, as a clause ("counting this stage opens
            each raw file's header ..."), with no closing full stop.
    """
    return f"not counted — {cost}. Pass --count-all."


@dataclass(frozen=True)
class StagePlan:
    """What a stage would run and check, and whether a re-run skips finished work."""

    stage: str
    title: str
    source_directory: Path | None
    runner_module: str
    checks: tuple[str, ...] = ()
    command: tuple[str, ...] = ()
    #: True when a re-run SKIPS work already complete; False when every job
    #: recomputes. Derived from the runner's own RESUMES_WORK declaration.
    resumes_work: bool = False
    #: The NUMBERS behind ``resumes_work``, when the runner can produce them.
    #: ``None`` means the runner exposes no ``preview_resume``, which is a
    #: different fact from "nothing to skip" and is reported as such.
    resume_preview: ResumePreview | None = None


@dataclass(frozen=True)
class StageResult:
    """How a stage ended: its return code (0 is success), its message and its details."""

    stage: str
    return_code: int
    message: str = ""
    details: dict[str, Any] = field(default_factory=dict)


#: The ``details["reason"]`` of a stage the config switched off. The pipeline
#: runs the optical-flow stages on every experiment and each returns at once,
#: rc=0, unless the config turns it on; such a run sends no
#: notification and is never called stale (`is_disabled`).
DISABLED_REASON = "disabled"


def disabled_result(stage: str, message: str) -> StageResult:
    """The result of a stage the config switched off: rc=0, marked as disabled.

    Args:
        stage: The stage name.
        message: Which setting turned it off, and how to turn it on.
    """
    return StageResult(stage, 0, message, {"skipped": True, "reason": DISABLED_REASON})


def is_disabled(details: Any) -> bool:
    """Whether a stage result's (or report's) ``details`` mark a switched-off stage.

    Args:
        details: A `StageResult.details` or a stage report's ``details`` block;
            anything that is not a mapping reads as not disabled.
    """
    return (
        isinstance(details, Mapping)
        and bool(details.get("skipped"))
        and details.get("reason") == DISABLED_REASON
    )


def config_patch_to_save(
    result: StageResult, *, test: bool
) -> Mapping[str, Any] | None:
    """The config changes a finished stage asks its caller to save, or `None`.

    The one place a caller reads a stage's proposed config patch. A test run
    saves nothing: it covers a reduced scope, and the patch it proposes
    describes that scope, not the experiment. A bio2tiff test export once
    narrowed the real `positions.selected` to its one test position, and every
    later stage with it.

    Args:
        result: The stage's result; its `details["config_patch"]` is read, and only
            when `return_code` is 0.
        test: Whether the run was a test run; `True` always returns `None`.
    """
    if test or result.return_code != 0:
        return None
    patch = (result.details or {}).get("config_patch")
    return patch if isinstance(patch, Mapping) and patch else None


class Runner(Protocol):
    """Structural contract every stage runner module satisfies.

    The registry imports a runner module and calls ``module.run(...)``. Typing the
    module as ``Runner`` lets the type checker verify the call site and removes the
    need for runtime signature introspection and int|None return-tolerance in
    ``run_stage`` — a runner returns a ``StageResult`` by contract.
    """

    def run(
        self,
        config: Mapping[str, Any],
        *,
        test: bool = False,
        progress_callback: ProgressCallback | None = None,
    ) -> StageResult: ...
