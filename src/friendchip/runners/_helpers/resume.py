"""Per-job resume records, co-located with the outputs they describe.

Phase R1 of the resume-and-reporting plan, and the mechanism behind the
proposed **[INV-21]**.

The bug this exists to kill
---------------------------
Deleting a position's outputs did not force a re-run — it silently skipped::

    $ rm -rf Tracking/Pos03
    $ friendchip tracking --config …
    Pos03/Phase — done                        <- printed three times
    0 done, 9 missing output(s)                                    19.8 s

``Tracking/checkpoints/Pos03_GFP_starvedDrug_tracking.json`` survived the deletion,
and the skip test read it and validated nothing::

    if ckpt and ckpt.get("completed"):
        skip

This is the fourth instance of one shape in a month, now a standing rule:

    A status record must be derived from, or validated against, the artifact it
    describes.

The design
----------
**There is no separate resume checkpoint. Resume is decided by asking the
output.** The record lives *inside the output directory*, is written **last** and
atomically, and is validated against what is actually on disk:

1. ``_job.json`` exists and parses
2. ``n_outputs`` matches the real file count
3. ``inputs_fingerprint`` matches the current inputs

``rm -rf <output dir>`` then forces a re-run by construction, and a job killed
mid-write leaves no manifest, so it re-runs and self-heals. Tier 3 additionally
catches "inputs changed underneath us" — re-segment a position and re-run
tracking, and today it skips, because the outputs exist but were computed from
masks that no longer do.

When a directory has **two owners**, the second one passes ``name=``. A stage that
writes IN PLACE beside another stage's outputs (``accessory_masks`` into
``segmentation``'s mask directories) must not reuse ``_job.json``: it would
overwrite the record the first stage resumes from, silently costing an hour of
GPU work on the next run. A differently-named record co-locates just as well —
``rm -rf`` still takes both — and the owner of the shared directory switches to
``owns_dir=False`` so the *other* stage's files no longer move its count.

One file per job keeps this concurrency-safe: workers each write their own,
with no contention. That was always right about the old design — only the
*location* was wrong. ``.friendchip/reports/`` stays per-stage and is a pure
reporting artifact; nothing here reads it, and no skip path may.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from friendchip.io.tempnames import is_writer_temp_name

from .scope import logger

JOB_MANIFEST_NAME = "_job.json"
SCHEMA_VERSION = 1

#: The reason every forced decision carries — one string, so a log can be grepped
#: for it. "Forced" covers ``--force`` and test mode alike: both ask for an answer
#: that ignores whatever record is on disk.
FORCED_REASON = "forced: recomputing regardless of any record"


@dataclass(frozen=True)
class ResumeDecision:
    """Whether a job may be skipped, and — always — why."""

    complete: bool
    reason: str

    def __bool__(self) -> bool:
        return self.complete


def load_manifest_items(path: Path) -> dict[str, Any]:
    """`items` of a movie resume manifest, or `{}` when absent/unreadable (= re-render).

    Args:
        path: The manifest file (e.g. ``_movies_manifest.json``); an ``items``
            that is not a dict also gives ``{}``.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = data.get("items") if isinstance(data, dict) else None
    return items if isinstance(items, dict) else {}


def job_manifest_path(output_dir: Path, name: str = JOB_MANIFEST_NAME) -> Path:
    """Where a stage's record for this directory lives.

    ``name`` exists for the case a directory has **two** owners. ``accessory_masks``
    writes its binary/shadow masks IN PLACE beside `segmentation`'s masks, so the
    `_job.json` already there is segmentation's — a second record under the same
    name would overwrite it and un-resume an hour of GPU work. A differently-named
    record co-locates just as well and cannot collide.

    Args:
        output_dir: The job's output directory, where its record lives.
        name: The record's file name; default ``_job.json``, another name for a
            second writer in the same directory.
    """
    return Path(output_dir) / name


def read_job_manifest(
    output_dir: Path, name: str = JOB_MANIFEST_NAME
) -> dict[str, Any] | None:
    """The record a stage wrote for this directory, or None if there is none.

    ``job_is_complete`` answers "may this be skipped?" and is the door for that
    question. This one is for the narrower case of a stage that must know WHICH
    CONTRACT an existing record was written under before it can ask: when a
    stage widens what its ``params`` cover, every record already on disk hashed
    the narrower set, so comparing the new hash against it would report every
    previously-correct output as "stage parameters changed". A record that says
    what it covers can be read as legacy instead — the same discipline as an
    absent fingerprint being optional rather than a contradiction.

    Returns the parsed object only when it is a dict; an unreadable or malformed
    record reads as absent, because a caller asking this question is deciding how
    much to trust it, never whether the work is done.

    Args:
        output_dir: The job's output directory, where its record lives.
        name: The record's file name; default ``_job.json``, another name for a
            second writer in the same directory.
    """
    path = job_manifest_path(output_dir, name)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


#: mtimes are compared on this grid, in nanoseconds.
#:
#: SMB/CIFS stores a mtime as a Windows FILETIME — 100 ns units — so copying a
#: locally-worked experiment back to the share PRESERVES the mtime and still
#: truncates the nanoseconds of every file that was written on ext4. Every resume
#: record written in the working copy is therefore stale the moment it reaches the
#: origin, and the next non-forced run recomputes hours of work over SMB with
#: nothing in the log saying why: it reads as an ordinary input change.
#:
#: Measured 2026-09-20 on the lab's network share, 25 files copied local→share:
#: the delta was exactly ``-(st_mtime_ns % 100)`` every time, INCLUDING the 15
#: samples whose remainder was ≥50. So the share TRUNCATES onto the 100 ns grid
#: rather than rounding, and quantising both sides onto that same grid makes them
#: agree EXACTLY. A coarser grid would only make them *usually* agree: with a 1 ms
#: grid, a file whose remainder is under 100 ns straddles a boundary — one file in
#: 10⁴, which is several per experiment.
_MTIME_GRID_NS = 100


def fingerprint_inputs(paths: Iterable[Path], *, grid_ns: int = _MTIME_GRID_NS) -> str:
    """Hash the identity of a job's inputs without reading them.

    ``(name, size, mtime_ns)`` per file costs one ``stat`` each — cheap enough to
    run on every resume check, and it changes when a mask is re-segmented, which
    is exactly the staleness the old checkpoints could not see.

    The mtime is quantised onto ``grid_ns`` so the same tree fingerprints the same
    on local disk and on the share — see :data:`_MTIME_GRID_NS`. ``grid_ns=1``
    reproduces the pre-2026-09-20 hash, which is what
    :func:`inputs_fingerprint_matches` needs to recognise a record written before
    this changed.

    Args:
        paths: The input files, in any order (sorted before hashing); a missing
            file is hashed as missing, not skipped. Only names, not directories,
            enter the hash.
        grid_ns: The mtime quantum in nanoseconds (default 100); ``1`` gives the
            old, unquantised hash.
    """
    h = hashlib.sha256()
    for p in sorted(Path(x) for x in paths):
        try:
            st = p.stat()
        except OSError:
            h.update(f"{p.name}|missing".encode())
            continue
        mtime = st.st_mtime_ns // grid_ns * grid_ns if grid_ns > 1 else st.st_mtime_ns
        h.update(f"{p.name}|{st.st_size}|{mtime}".encode())
    return "sha256:" + h.hexdigest()


def inputs_fingerprint_matches(recorded: str, paths: Iterable[Path]) -> bool:
    """Does ``recorded`` still describe ``paths``?

    Accepts the pre-2026-09-20 spelling as well, because the hash's VALUE changed
    when the mtime grid went in: without this, the first run after the upgrade
    would invalidate every manifest on every machine — turning a fix for a
    needless recompute into one last needless recompute everywhere. An empty
    ``recorded`` is not a contradiction; records written before the fingerprints
    existed have none.

    Args:
        recorded: The ``inputs_fingerprint`` a record holds (``"sha256:…"``);
            empty passes.
        paths: The job's current input files.
    """
    if not recorded:
        return True
    items = list(paths)
    if recorded == fingerprint_inputs(items):
        return True
    return recorded == fingerprint_inputs(items, grid_ns=1)


def fingerprint_params(params: Mapping[str, Any] | None) -> str:
    """Stable hash of a stage's own config section.

    Changing a tracking parameter must invalidate its outputs. Same device
    ``growth_database`` already uses for provenance.

    Args:
        params: The settings to hash, JSON-serialised with sorted keys (other
            types through ``str``). ``None``, empty or unserialisable gives
            ``""``, which `job_is_complete` never treats as a change.
    """
    if not params:
        return ""
    try:
        blob = json.dumps(params, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return ""
    return "sha256:" + hashlib.sha256(blob.encode()).hexdigest()


#: Why a record that cannot say what it was computed with is stale.
PARAMS_UNRECORDED_REASON = (
    "record predates its parameter fingerprint (re-run the stage)"
)
NO_RECORD_REASON = (
    "no record: written before this stage recorded its parameters (re-run the stage)"
)


def write_job_manifest(
    output_dir: Path,
    *,
    stage: str,
    job: str,
    outputs: Iterable[Path] | None = None,
    inputs: Iterable[Path] | None = None,
    params: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
    name: str = JOB_MANIFEST_NAME,
    stamp_code: bool = False,
) -> Path:
    """Record a completed job **beside its outputs**. Call this LAST.

    Written atomically via temp + ``os.replace``, so a job killed part-way leaves
    either no manifest or a complete one — never a partial record claiming work
    that did not finish.

    Args:
        output_dir: The directory the job wrote (created if absent); the record
            goes inside it.
        stage: The stage's name, stored in the record.
        job: The job's label (e.g. a position and channel), stored in the
            record.
        outputs: The files the job wrote; only their names are stored, sorted,
            with their count.
        inputs: The job's input files, fingerprinted by name, size and mtime
            (`fingerprint_inputs`); ``None`` is no inputs.
        params: The settings the job's output depends on (`fingerprint_params`);
            ``None`` or empty records no parameter fingerprint.
        extra: More keys merged into the record last (they can overwrite the
            standard ones).
        name: The record's file name; default ``_job.json``, another name for a
            second writer in the same directory.
        stamp_code: Also record the code that wrote the outputs (version,
            commit, dirty; `friendchip.stages.reports.code_stamp`), for a stage
            that keeps a split whose record matches: `friendchip status` names
            the splits another version wrote. Provenance only, outside every
            comparison.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    listed = sorted(Path(p).name for p in (outputs or []))
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "stage": stage,
        "job": job,
        "n_outputs": len(listed),
        "outputs": listed,
        "inputs_fingerprint": fingerprint_inputs(inputs or []),
        "params_sha256": fingerprint_params(params),
    }
    if stamp_code:
        from friendchip.stages.reports import CODE_STAMP_KEY, code_stamp

        payload[CODE_STAMP_KEY] = code_stamp()
    if extra:
        payload.update(dict(extra))

    path = job_manifest_path(output_dir, name)
    fd, tmp = tempfile.mkstemp(dir=str(output_dir), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=1)
        os.replace(tmp, path)
    except BaseException:  # Ctrl-C too: the temp file must not outlive it
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


def _count_outputs(
    output_dir: Path, suffixes: tuple[str, ...] | None, name: str = JOB_MANIFEST_NAME
) -> int:
    n = 0
    skip = {JOB_MANIFEST_NAME, name}
    for p in output_dir.iterdir():
        if not p.is_file() or p.name in skip or is_writer_temp_name(p.name):
            continue
        if suffixes and not p.name.lower().endswith(suffixes):
            continue
        n += 1
    return n


def job_is_complete(
    output_dir: Path,
    *,
    inputs: Iterable[Path] | None = None,
    params: Mapping[str, Any] | None = None,
    suffixes: tuple[str, ...] | None = None,
    check_inputs: bool = False,
    deep: bool = False,
    owns_dir: bool = True,
    name: str = JOB_MANIFEST_NAME,
    force: bool = False,
    require_params: bool = False,
) -> ResumeDecision:
    """May this job be skipped? Presence alone is never enough.

    ``check_inputs`` gates tier 3 (R5 in the plan) because turning it on makes
    previously-skipped work start re-running — a real behaviour change that
    should land on its own, not as a side effect of adopting the helper.

    ``owns_dir=False`` is for a manifest describing a NAMED SUBSET of a directory
    it shares with other outputs (``growth_radius_analysis`` writes its two
    reused CSVs beside plots, a range table and the index it always recomputes).
    The whole-directory file count is meaningless there, so it is replaced by the
    exact check it was ever a proxy for: every recorded output is still present.
    It is also what a directory with a SECOND writer needs — ``accessory_masks``
    drops a ``_binary.tif`` beside every one of ``segmentation``'s masks, which
    doubles the count of a directory segmentation is otherwise right about.

    ``name`` selects which record to read when a directory holds more than one
    (see :func:`job_manifest_path`).

    ``require_params`` (with ``params`` given) withdraws the legacy allowance for
    THIS stage: a record with no ``params_sha256`` is not complete, because it
    cannot say what it was computed with. Opt-in per stage — the user's call for
    the stages whose records predated a full fingerprint.

    ``force`` is the caller's ``--force`` (or its test mode): the answer is "not
    complete" before any record is read, so no fingerprint is paid for an answer
    that will be ignored. It lives HERE, at the one door, because for its first
    months the flag was honoured by only three of the stages that resumed — the
    rest read it nowhere and resumed straight past it.
    A rule in the maintainers' test suite requires every run-path caller to
    pass it.

    Always returns a *reason*; pass the decision to `log_resume_decision`, which
    says it either way ("Skipping …" / "Running …").

    Args:
        output_dir: The job's output directory, where its record lives.
        inputs: The job's current input files, compared with the recorded
            fingerprint (`fingerprint_inputs`: name, size and mtime) only when
            ``check_inputs`` is set, ignored otherwise; ``None`` is no inputs.
        params: The settings the job's output depends on (`fingerprint_params`);
            ``None`` or empty skips the parameter check. A recorded fingerprint
            that differs is a change; a record without one passes unless
            ``require_params`` is set.
        suffixes: Lower-case file-name endings that count as outputs in the
            whole-directory count (e.g. ``(".tif",)``); ``None`` counts every
            file except the records and writer temps.
        check_inputs: Also compare the recorded input fingerprint with
            ``inputs`` (an empty recorded one passes).
        deep: Also require every recorded output file to be present when the
            job owns the directory (always required with ``owns_dir=False``).
        owns_dir: ``True`` when the job owns the whole directory (the file count
            must match); ``False`` for a named subset (every recorded output must
            be present instead).
        name: The record's file name; default ``_job.json``, another name for a
            second writer in the same directory.
        force: The caller's ``--force`` or test mode: answer "not complete"
            without reading the record.
        require_params: With ``params`` given, a record holding no parameter
            fingerprint is not complete, instead of being accepted as legacy.
    """
    if force:
        return ResumeDecision(False, FORCED_REASON)
    output_dir = Path(output_dir)
    path = job_manifest_path(output_dir, name)
    if not path.is_file():
        return ResumeDecision(False, "no manifest")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return ResumeDecision(False, f"unreadable manifest ({exc})")
    if not isinstance(data, dict):
        return ResumeDecision(False, "malformed manifest")

    # The record must be one THIS helper wrote. `write_job_manifest` always emits
    # `n_outputs` (int) and `outputs` (list of names), so a record without them —
    # `{}` is the extreme — is not a completion claim, it is a file that happens
    # to parse. Every later check reads a field through `.get`, so each one in turn
    # found nothing to object to and the verdict came back COMPLETE with no outputs
    # on disk at all: the count check needs `n_outputs`, the missing-output check
    # defaults `outputs` to `[]`, and both fingerprint checks skip on an empty
    # recorded value. `segmentation` calls this with owns_dir=False and would then
    # count the channel as done.
    #
    # This is NOT the deliberate legacy allowance: a record written before the
    # fingerprints existed omits `inputs_fingerprint`/`params_sha256`, and those
    # stay optional. An EMPTY `outputs` list is also legitimate — `data_quality`'s
    # record IS its output — so the test is on the fields' presence and type, not
    # on them being non-empty.
    expected = data.get("n_outputs")
    listed = data.get("outputs")
    if not isinstance(expected, int) or isinstance(expected, bool):
        return ResumeDecision(False, "manifest records no output count")
    if not isinstance(listed, list) or not all(isinstance(n, str) for n in listed):
        return ResumeDecision(False, "manifest records no usable output list")
    if len(listed) != expected:
        return ResumeDecision(
            False,
            f"manifest is inconsistent with itself "
            f"(n_outputs={expected}, {len(listed)} listed)",
        )

    if owns_dir:
        try:
            actual = _count_outputs(output_dir, suffixes, name)
        except OSError as exc:
            return ResumeDecision(False, f"output dir unreadable ({exc})")
        if actual != expected:
            return ResumeDecision(
                False, f"{actual} output(s) on disk, manifest says {expected}"
            )

    if deep or not owns_dir:
        missing = [n for n in listed if not (output_dir / n).is_file()]
        if missing:
            return ResumeDecision(
                False, f"{len(missing)} recorded output(s) missing (e.g. {missing[0]})"
            )

    recorded_params = data.get("params_sha256") or ""
    current_params = fingerprint_params(params)
    if require_params and current_params and not recorded_params:
        return ResumeDecision(False, PARAMS_UNRECORDED_REASON)
    if recorded_params and current_params and recorded_params != current_params:
        return ResumeDecision(False, "stage parameters changed")

    if check_inputs:
        recorded = data.get("inputs_fingerprint") or ""
        if not inputs_fingerprint_matches(recorded, inputs or []):
            return ResumeDecision(False, "inputs changed")

    return ResumeDecision(True, "complete")


def item_fingerprint(
    *,
    inputs: Iterable[Path] | None = None,
    params: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """The pair of hashes that decides whether ONE item in a shared directory is stale.

    Same two questions ``job_is_complete`` asks — did the inputs move, did the
    parameters change — recorded per item rather than per directory.

    Args:
        inputs: The job's input files, fingerprinted by name, size and mtime
            (`fingerprint_inputs`); ``None`` is no inputs.
        params: The settings the job's output depends on (`fingerprint_params`);
            ``None`` or empty records no parameter fingerprint.
    """
    return {
        "inputs_fingerprint": fingerprint_inputs(inputs or []),
        "params_sha256": fingerprint_params(params),
    }


def item_is_complete(
    output_dir: Path,
    item: str,
    items: Mapping[str, Any] | None,
    *,
    inputs: Iterable[Path] | None = None,
    params: Mapping[str, Any] | None = None,
    force: bool = False,
) -> ResumeDecision:
    """May this ONE output be skipped? The per-item analogue of ``job_is_complete``.

    ``job_is_complete`` decides a whole directory, which is the wrong granularity
    where one directory holds many independently-produced outputs — every
    position's movie lands in the same condition directory, and a directory-wide
    count cannot say *which* position is stale. ``items`` is the record the stage
    wrote beside those outputs, keyed by filename.

    Presence is still never enough ([INV-21]): the item must be **recorded**, its
    file must be on disk, and both fingerprints must match. An unrecorded file is
    deliberately not complete — that is the case where a previous run's leftover
    would otherwise answer this run's question, which is the whole reason the
    verification sweep exists.

    ``force``: as for ``job_is_complete`` — "not complete", before any record is
    read.

    Unlike ``job_is_complete`` there is no legacy allowance for a record without
    ``params_sha256``: every per-item record has carried one since the first
    (``item_fingerprint`` always writes it), so a record lacking it was not
    written by this helper and cannot say what it was computed with.

    Args:
        output_dir: The shared directory holding the item's file.
        item: The output's file name, the key in ``items``.
        items: The stage's per-item record (`load_manifest_items`); ``None`` or
            not a mapping means nothing is recorded.
        inputs: The job's input files, fingerprinted by name, size and mtime
            (`fingerprint_inputs`); ``None`` is no inputs.
        params: The settings the job's output depends on (`fingerprint_params`);
            ``None`` or empty fingerprints as ``""``. The recorded hash must equal
            it exactly: an empty one fails when ``params`` is given (unlike
            `job_is_complete`), and a record without one always fails.
        force: Answer "not complete" without reading the record.
    """
    if force:
        return ResumeDecision(False, FORCED_REASON)
    if not isinstance(items, Mapping):
        return ResumeDecision(False, "no item record")
    recorded = items.get(item)
    if not isinstance(recorded, Mapping):
        return ResumeDecision(False, "not recorded")
    if not (Path(output_dir) / item).is_file():
        return ResumeDecision(False, "recorded output missing")
    current = item_fingerprint(inputs=inputs, params=params)
    if recorded.get("params_sha256") != current["params_sha256"]:
        return ResumeDecision(False, "parameters changed")
    # Through the matcher, not a bare `!=`: it also accepts a record written
    # before the mtime grid went in, so an upgrade does not invalidate
    # every per-item record on disk.
    if not inputs_fingerprint_matches(
        str(recorded.get("inputs_fingerprint") or ""), inputs or []
    ):
        return ResumeDecision(False, "inputs changed")
    return ResumeDecision(True, "complete")


def log_resume_decision(job: str, decision: ResumeDecision) -> None:
    """Say why, either way. Silence is what made the original bug invisible.

    Args:
        job: The job's label, as the log line names it.
        decision: The `job_is_complete` / `item_is_complete` answer; its
            ``reason`` is logged at INFO as "Skipping" or "Running".
    """
    if decision.complete:
        logger.info("Skipping %s — %s", job, decision.reason)
    else:
        logger.info("Running %s — %s", job, decision.reason)


def manifest_contradicts_disk(
    output_dir: Path,
    *,
    inputs: Iterable[Path] | None = None,
    params: Mapping[str, Any] | None = None,
    suffixes: tuple[str, ...] | None = None,
    check_inputs: bool = False,
    owns_dir: bool = True,
    name: str = JOB_MANIFEST_NAME,
    require_params: bool = False,
    require_manifest: bool = False,
) -> str | None:
    """The reason this job's own record disagrees with what is on disk, else None.

    The **verification** counterpart to :func:`job_is_complete`, which answers the
    resume question. A `verify_*` that only asks "does the file exist?" gets
    strictly MORE permissive with time — every run leaves its outputs in place, so
    the next run's verifier is satisfied by the previous run's work. Measured on
    ``growth_radius_movies`` (2026-08-09): a stage whose own message read "Wrote 0
    interface movie(s)" carried ``checkpoint: verified`` against 28 movies rendered
    nine hours earlier at different radii.

    **An ABSENT manifest is not a contradiction** and returns ``None``. Every
    experiment processed before its stage learned to write one has no record at
    all, and failing all of them would be a reporting regression rather than a
    finding — the same back-compat discipline as the readers that still accept
    pre-suffix filenames. What this catches is a record that is *present and
    disagrees*: outputs it lists that are gone, a file count that moved, stage
    parameters that changed since. Those are contradictions no re-derived
    expectation can see, because the expectation is derived from the same config
    the outputs were supposed to follow.

    A stage may opt out of that allowance (user 2026-10-18):
    ``require_manifest`` makes an absent record the contradiction, and
    ``require_params`` a record without a parameter fingerprint — for stages
    whose old outputs cannot say what they were computed with.

    Args:
        output_dir: The job's output directory, where its record lives.
        inputs: The job's current input files, compared with the recorded
            fingerprint (`fingerprint_inputs`: name, size and mtime) only when
            ``check_inputs`` is set, ignored otherwise; ``None`` is no inputs.
        params: The settings the job's output depends on (`fingerprint_params`);
            ``None`` or empty skips the parameter check. A recorded fingerprint
            that differs is a contradiction; a record without one passes unless
            ``require_params`` is set.
        suffixes: Lower-case file-name endings that count as outputs in the
            whole-directory count (e.g. ``(".tif",)``); ``None`` counts every
            file except the records and writer temps.
        check_inputs: Also compare the recorded input fingerprint with
            ``inputs`` (an empty recorded one passes).
        owns_dir: ``True`` when the job owns the whole directory (the file count
            must match too); ``False`` for a named subset (no count). Every
            recorded output must be present either way.
        name: The record's file name; default ``_job.json``, another name for a
            second writer in the same directory.
        require_params: With ``params`` given, a record holding no parameter
            fingerprint is not complete, instead of being accepted as legacy.
        require_manifest: Treat an absent record as a contradiction instead of
            returning ``None``.
    """
    if not job_manifest_path(output_dir, name).is_file():
        return NO_RECORD_REASON if require_manifest else None
    decision = job_is_complete(
        output_dir,
        inputs=inputs,
        params=params,
        suffixes=suffixes,
        check_inputs=check_inputs,
        deep=True,
        owns_dir=owns_dir,
        name=name,
        require_params=require_params,
    )
    return None if decision.complete else decision.reason
