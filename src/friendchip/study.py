"""A *study* — the set of experiments that belong together across microscopes.

The share files raw data per instrument (``<share>/<instrument>/<pair>/<date>/``),
which is the right archive layout and the wrong analysis one: the same strain
pair is imaged on two microscopes, so every cross-experiment reader that walks
ONE tree (``aggregate``, ``unified_explore``, ``growth_significance_multi``)
reaches half the study. The share also refuses symlinks, so a link farm cannot
join the trees.

A study is therefore a **directory with a registry**, ``friendchip_study.json``::

    {
      "study_schema": 1,
      "name": "StrainA+StrainB_Glu_Dose0-20",
      "include": [".../scope1/StrainA+StrainB_Glu_Dose0-20/*",
                  ".../scope2/StrainA+StrainB_Glu_Dose0-20/*"],
      "exclude": {".../StrainA+StrainB_Glu_Dose0-20/<date>": "timelapse break at frame 232"},
      "notes": ""
    }

Three rules keep it from becoming the status record that outlives its subject
([INV-21]):

* **Membership is derived, never enumerated.** ``include`` holds GLOBS, so a new
  date on either microscope joins with no edit; the only hand-written lines are
  exclusions, each with its reason. :func:`sync_studies` writes and refreshes the
  registries from a scan of the instrument trees and reports the delta.
* **The outputs carry a fingerprint of their inputs, beside them.** ``aggregate``
  and ``growth-database`` write ``_study_manifest.json`` into the study directory
  recording, per member, the content hash of the files read and the hash of the
  analysis parameters — the two hashes ``growth_database`` already uses for
  identity, because a re-run with new parameters is not the same data with a
  fresher mtime, and Samba mtimes lie. :func:`study_status` re-derives both from
  disk and names any member that moved, vanished, or appeared since.
* **A study without a manifest is "unregistered", never "current".** A
  hand-assembled ``unified_growth_data.csv`` has no members to fingerprint, so
  the answer is "cannot judge", stated.

``microscope`` is recorded per member from the experiment's config
(``experiment.microscope``), else the ``Microscope <name>`` path segment, else
the raw file's vendor — so the blocking factor the layout used to encode
implicitly is a column every cross-experiment table carries.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from friendchip.config.adapters import origin_directory
from friendchip.config.store import (
    DEFAULT_CONFIG_FILENAME,
    load_config,
    save_json_atomic,
)
from friendchip.io.discovery import MICROSCOPY_EXTENSIONS
from friendchip.io.scopes import (
    GROWTH_DATA_NAME,
    SCOPE_RECORD_NAME,
    WHOLE_CHAMBER,
    data_quality_verdict,
    growth_data_csv,
    scopes_available,
)
from friendchip.runners._helpers import ANALYSIS_DIR_NAME, expand_roots

logger = logging.getLogger("friendchip.study")

STUDY_FILENAME = "friendchip_study.json"
STUDY_MANIFEST_FILENAME = "_study_manifest.json"
STUDY_SCHEMA = 1

RAW_SUFFIXES = MICROSCOPY_EXTENSIONS
_VENDOR_BY_SUFFIX = {".lif": "Leica", ".nd2": "Nikon"}
_MICROSCOPE_SEGMENT = "Microscope "

# Files `aggregate` reads per member. Its manifest fingerprints exactly these, so
# a change in any of them is "stale" and a change elsewhere (a movie re-rendered)
# is not.
#: `aggregate` reads `whole_chamber/growth_data.csv`. A pre-scope tree's root
#: `growth_data.csv` is never read, so it is no input: listed, a
#: re-analysed tree that kept it read stale whenever it moved.
#: `unified_explore.py` carries a parity copy (`StudyManifestParityTests`).
AGGREGATE_INPUTS = (
    f"{WHOLE_CHAMBER}/{GROWTH_DATA_NAME}",
    "factors.csv",
    "factors.json",
    "cm_concentrations.csv",
)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


@dataclass
class Study:
    name: str
    include: list[str] = field(default_factory=list)
    exclude: dict[str, str] = field(default_factory=dict)
    notes: str = ""
    created: str = ""
    last_synced: str = ""
    # What the last sync SAW, kept only so the next sync can say what is new.
    # Never read to decide work — membership always comes from `include`.
    members_at_last_sync: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        return {"study_schema": STUDY_SCHEMA, **d}


def study_path(study_dir: str | Path) -> Path:
    return Path(study_dir).expanduser().resolve() / STUDY_FILENAME


def load_study(study_dir: str | Path) -> Study:
    path = study_path(study_dir)
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        raise FileNotFoundError(
            f"{path} not found — not a study directory. Create one with "
            "`friendchip study sync`, or pass --roots instead of --study."
        ) from None
    if not isinstance(raw, Mapping):
        raise ValueError(f"{path}: expected a JSON object")
    exclude = raw.get("exclude") or {}
    if isinstance(exclude, list):  # tolerate a bare list: reason unknown
        exclude = {str(p): "" for p in exclude}
    return Study(
        name=str(raw.get("name") or path.parent.name),
        include=[str(p) for p in (raw.get("include") or [])],
        exclude={str(k): str(v) for k, v in dict(exclude).items()},
        notes=str(raw.get("notes") or ""),
        created=str(raw.get("created") or ""),
        last_synced=str(raw.get("last_synced") or ""),
        members_at_last_sync=[str(p) for p in (raw.get("members_at_last_sync") or [])],
    )


def save_study(study_dir: str | Path, study: Study) -> Path:
    path = study_path(study_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_json_atomic(path, study.to_json())
    return path


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------


@dataclass
class Member:
    experiment_dir: str
    date: str
    strain_condition: str
    microscope: str
    analysis_root: str | None  # None = not analysed yet
    axis: str  # the bound group_by factor, "" if unknown
    excluded_reason: str | None = None


def raw_files(exp_dir: Path) -> list[Path]:
    try:
        return sorted(p for p in exp_dir.iterdir() if p.suffix.lower() in RAW_SUFFIXES)
    except OSError:
        return []


def has_archive_name(path: Path) -> bool:
    """Whether a directory's own name marks it as archive or scratch.

    The one name rule of a study: ``study sync``, ``study status`` and the study
    builds all leave such a directory out.

    Args:
        path: The directory. Only its last component is read: a name starting
            with ``.`` or ``_``.
    """
    return path.name.startswith((".", "_"))


#: Why a study build skipped a directory its include globs reached: the two
#: halves of `is_experiment_dir`, the rule ``study status`` asks.
SKIPPED_BY_NAME = "by name"
SKIPPED_NO_EXPERIMENT = "no experiment"

_SKIP_NOTE_PREFIX = {
    SKIPPED_BY_NAME: (
        "Skipped by name (starts with '_' or '.', as study sync and study "
        "status do)"
    ),
    SKIPPED_NO_EXPERIMENT: (
        "Skipped as no experiment (no friendchip_config.json, Metadata.txt or "
        "raw .lif/.nd2, as study status does)"
    ),
}


def study_build_dirs(
    dirs: Iterable[Path], given: Iterable[Path] = ()
) -> tuple[list[Path], dict[str, str]]:
    """Split a study build's directories into the ones read and the ones skipped.

    A study build reads the directories ``study status`` can call members: each
    one `is_experiment_dir` accepts. A directory with an archive name
    (`has_archive_name`) or with a growth table but no config, sample
    sheet or raw file is skipped. One the caller named outside the
    study (``--roots``, a registry file) is kept whatever it holds: the user
    asked for it.

    Args:
        dirs: The resolved directories, in build order.
        given: Directories resolved from the sources other than the study's
            include globs; never skipped. Compared by physical path.
    """
    import os

    asked = {os.path.realpath(d) for d in given}
    kept: list[Path] = []
    skipped: dict[str, str] = {}
    for d in dirs:
        if os.path.realpath(d) in asked or is_experiment_dir(d):
            kept.append(d)
        elif has_archive_name(d):
            skipped[str(d)] = SKIPPED_BY_NAME
        else:
            skipped[str(d)] = SKIPPED_NO_EXPERIMENT
    return kept, skipped


def study_skip_notes(skipped: Mapping[str, str]) -> list[str]:
    """The lines a study build logs for the directories it skipped, one per reason.

    Args:
        skipped: ``{directory: reason}``, as `study_build_dirs` returns it.
    """
    notes: list[str] = []
    for reason, prefix in _SKIP_NOTE_PREFIX.items():
        names = [d for d, why in skipped.items() if why == reason]
        if names:
            notes.append(f"{prefix}: {', '.join(names)}")
    return notes


def is_experiment_dir(path: Path) -> bool:
    """A directory that holds an experiment: a config, a sample sheet, or raw data.

    Args:
        path: The candidate directory. One whose name starts with ``.`` or ``_``
            (archive or scratch) never counts.
    """
    return not has_archive_name(path) and holds_experiment(path)


def holds_experiment(path: Path) -> bool:
    """Whether a directory holds a config, a sample sheet or raw data, whatever its name.

    The content half of `is_experiment_dir`, for a caller that has already
    settled the name half: ``aggregate`` names an unanalysed member by it.

    Args:
        path: The candidate directory.
    """
    if not path.is_dir():
        return False
    if (path / DEFAULT_CONFIG_FILENAME).is_file() or (path / "Metadata.txt").is_file():
        return True
    return bool(raw_files(path))


def microscope_of(exp_dir: str | Path, config: Mapping[str, Any] | None = None) -> str:
    """The instrument an experiment was imaged on, from the most explicit source.

    1. ``experiment.microscope`` in the config (a user can always state it);
    2. a ``Microscope <name>`` segment in the path — the share's own layout;
    3. the raw file's vendor (``.lif`` → Leica, ``.nd2`` → Nikon);
    4. ``""`` — unknown, and left blank rather than guessed.

    Args:
        exp_dir: The experiment directory; its resolved path and its raw files
            are read.
        config: The experiment's loaded config, for ``experiment.microscope``;
            None skips that source (the config is not loaded here).
    """
    exp = Path(exp_dir)
    if config is not None:
        section = config.get("experiment")
        if (
            isinstance(section, Mapping)
            and str(section.get("microscope") or "").strip()
        ):
            return str(section["microscope"]).strip()
    for part in reversed(exp.resolve().parts):
        if part.startswith(_MICROSCOPE_SEGMENT) and len(part) > len(
            _MICROSCOPE_SEGMENT
        ):
            return part[len(_MICROSCOPE_SEGMENT) :].strip()
    # A `.tiffset` (imported TIFFs) says nothing of the microscope: None, unknown.
    vendors = {_VENDOR_BY_SUFFIX.get(p.suffix.lower()) for p in raw_files(exp)}
    if len(vendors) == 1:
        return next(iter(vendors)) or ""
    return ""


def _load_config_quiet(exp_dir: Path) -> dict[str, Any]:
    cfg_path = exp_dir / DEFAULT_CONFIG_FILENAME
    if not cfg_path.is_file():
        return {}
    try:
        return load_config(cfg_path)
    except Exception as exc:  # noqa: BLE001 - besteffort: provenance is best-effort
        logger.warning("Config unreadable at %s: %s", cfg_path, exc)
        return {}


def bound_axis(exp_dir: Path, config: Mapping[str, Any] | None = None) -> str:
    """The factor this experiment groups by: its run's record first, else its config.

    Args:
        exp_dir: The experiment directory; ``Growth_rates_analysis/factors.json``
            under it is read first.
        config: The experiment's loaded config, read for
            ``analysis.factors.group_by`` when the record names none; None loads
            it from ``exp_dir``.
    """
    profile = exp_dir / ANALYSIS_DIR_NAME / "factors.json"
    if profile.is_file():
        try:
            roles = json.loads(profile.read_text()).get("roles") or {}
            if roles.get("group_by"):
                return str(roles["group_by"])
        except (OSError, ValueError) as exc:
            logger.warning("factors.json unreadable at %s: %s", profile, exc)
    cfg = config if config is not None else _load_config_quiet(exp_dir)
    fac = (
        (cfg.get("analysis") or {}).get("factors") if isinstance(cfg, Mapping) else None
    )
    if isinstance(fac, Mapping):
        return str(fac.get("group_by") or "")
    return ""


def describe_member(exp_dir: Path, *, excluded_reason: str | None = None) -> Member:
    config = _load_config_quiet(exp_dir)
    analysis = exp_dir / ANALYSIS_DIR_NAME
    # Identity (date, pair, instrument) is read from the ORIGIN under "work
    # locally" staging — the working copy is a scratch path — and from the
    # actual location otherwise: a config's recorded source_directory is stale
    # after a move, and a study is exactly the thing that walks moved trees.
    # Keyed on origin_directory being SET, the same rule growth_database uses.
    staged_origin = origin_directory(config) if config else ""
    identity = Path(staged_origin) if staged_origin else exp_dir
    return Member(
        experiment_dir=str(exp_dir),
        date=identity.name,
        strain_condition=identity.parent.name,
        microscope=microscope_of(identity, config),
        analysis_root=str(analysis)
        if growth_data_csv(analysis).is_file()
        else None,
        axis=bound_axis(exp_dir, config),
        excluded_reason=excluded_reason,
    )


def study_members(study: Study, *, with_excluded: bool = False) -> list[Member]:
    """Every experiment directory the registry currently resolves to.

    Excluded members are dropped unless ``with_excluded`` — then they are listed
    with their reason, so a status listing can show WHY a date is absent.

    Args:
        study: The loaded study registry; its ``include`` globs and ``exclude``
            patterns are expanded on disk.
        with_excluded: Also list the excluded experiments, each carrying its
            exclusion reason.
    """
    members = [
        describe_member(d)
        for d in expand_roots(study.include, exclude=study.exclude)
        if is_experiment_dir(d)
    ]
    if with_excluded:
        for pat, reason in study.exclude.items():
            for d in expand_roots([pat]):
                if is_experiment_dir(d):
                    members.append(
                        describe_member(
                            d, excluded_reason=reason or "(no reason recorded)"
                        )
                    )
    return members


def axis_disagreement(members: Iterable[Member]) -> dict[str, list[str]]:
    """{axis: [experiment dirs]} when the members bind more than one axis, else {}.

    Two experiments that varied DIFFERENT factors cannot share one aggregate
    (`aggregate` refuses them); saying so at sync time is cheaper than at
    aggregate time.

    Args:
        members: The study's members; excluded ones and those with no bound axis
            are ignored.
    """
    by_axis: dict[str, list[str]] = {}
    for m in members:
        if m.excluded_reason is None and m.axis:
            by_axis.setdefault(m.axis, []).append(m.experiment_dir)
    return by_axis if len(by_axis) > 1 else {}


# ---------------------------------------------------------------------------
# Sync: derive the registries from the instrument trees
# ---------------------------------------------------------------------------


@dataclass
class SyncReport:
    studies_root: str
    created: list[str] = field(default_factory=list)  # study names
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    includes_added: dict[str, list[str]] = field(default_factory=dict)
    members_added: dict[str, list[str]] = field(default_factory=dict)
    members_removed: dict[str, list[str]] = field(default_factory=dict)
    #: {pair: {dir: reason}} — members that left the snapshot because the registry now
    #: EXCLUDES them. Kept apart from ``members_removed``: a directory still on the
    #: share that the person just excluded is not one that vanished, and "vanished"
    #: sends the reader hunting for lost data.
    members_excluded: dict[str, dict[str, str]] = field(default_factory=dict)
    axis_disagreements: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    #: Instrument roots that could not be listed at all. A registry whose
    #: experiments are all missing means something very different depending on
    #: this: with every root readable it is a CONFIRMED absence, and with one
    #: unreadable it may be an unmounted share. Reported either way, never
    #: conflated.
    unreadable_roots: list[str] = field(default_factory=list)
    #: Studies reconciled from their own registry because discovery returned no
    #: pair directory for them — the case the pair loop structurally cannot see.
    reconciled_only: list[str] = field(default_factory=list)
    #: Globs added to the corpus study (the root's own registry), for pairs with an
    #: experiment it did not reach.
    corpus_includes_added: list[str] = field(default_factory=list)
    applied: bool = False

    @property
    def sources_incomplete(self) -> bool:
        """True when an absence cannot be confirmed, because a root did not read."""
        return bool(self.unreadable_roots)


def _scan_instruments_detailed(
    instrument_globs: Iterable[str],
) -> tuple[dict[str, list[Path]], list[str]]:
    """({pair name: [<instrument>/<pair> dirs]}, the roots it could not list).

    Each glob names an *experiment-data* root whose children are pair
    directories and grandchildren are experiment dates. A pair directory
    counts when at least one child is an experiment; names starting with ``_``
    or ``.`` are archive/scratch by the share's own convention and are skipped.

    The second half matters only to ``sync_studies``, and only for one question:
    a pair with no surviving experiment is a CONFIRMED absence when every root
    read, and merely unverifiable when one did not. Collapsing the two would let
    an unmounted share be reported as data that vanished.
    """
    pairs: dict[str, list[Path]] = {}
    unreadable: list[str] = []
    for root in expand_roots(list(instrument_globs)):
        try:
            children = sorted(p for p in root.iterdir() if p.is_dir())
        except OSError as exc:
            logger.warning("Cannot list %s: %s", root, exc)
            unreadable.append(str(root))
            continue
        for pair_dir in children:
            if has_archive_name(pair_dir):
                continue
            try:
                has_experiment = any(
                    is_experiment_dir(d) for d in pair_dir.iterdir() if d.is_dir()
                )
            except OSError as exc:
                # A pair directory that will not list is the same class as a
                # root that will not: unknown, not empty.
                logger.warning("Cannot list %s: %s", pair_dir, exc)
                unreadable.append(str(pair_dir))
                continue
            if has_experiment:
                pairs.setdefault(pair_dir.name, []).append(pair_dir)
    return pairs, unreadable


def _registry_dirs(root: Path) -> list[Path]:
    """Child directories of *root* that already hold a study registry.

    Children only: the corpus study's registry lives at ``root`` itself and is
    the UNION of the per-pair ones, so a sync must never treat it as a pair.
    An unreadable root yields nothing — there is then no registry to reconcile
    and nothing is claimed about one.
    """
    try:
        children = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError:
        return []
    return [d for d in children if study_path(d).is_file()]


def sync_studies(
    studies_root: str | Path,
    instrument_globs: Iterable[str],
    *,
    apply: bool = False,
) -> SyncReport:
    """Create or refresh one study per pair found under the instrument roots.

    A registry that exists keeps its exclusions and notes; only ``include``
    grows (a new instrument for a known pair) and the member snapshot moves.
    Nothing is ever removed from a registry by a sync — a member that vanished
    is REPORTED, because a directory that disappeared from the share is a
    question for a person, not a line to drop. ``apply=False`` is a dry run
    that returns the same report without writing.

    **The scope is discovery UNION the registries already under the root**, and
    that union is the whole point. Discovery returns a pair only
    when at least one of its experiments is visible, so iterating discovery
    alone means a pair whose LAST date disappeared never reaches the
    vanished-member comparison at all: the command reports success for its
    siblings and says nothing about it — the exact case "a vanished member is
    named" exists for, missed because the pair had no survivor to carry it into
    the loop. The sync test deleted one date while another of the same pair
    survived, so it could not see the zero-survivor boundary.

    A registry reached only this way is reconciled, never re-derived: its
    ``include`` does not grow (nothing was discovered to add) and its
    exclusions and notes are untouched, which is what keeps a hand-narrowed arm
    (a study split by grouping factor, each arm listing its members) from being
    widened back. And when an
    instrument root could not be listed, the absence is reported as
    unverifiable rather than as data that vanished — an unmounted share must not
    read as a deletion — and ``apply=True`` writes nothing at all: no registry,
    no new include, no snapshot (the report is still filled in).

    Args:
        studies_root: The directory holding one study directory per pair (``~``
            is expanded).
        instrument_globs: Glob patterns (``~`` allowed) for the instrument data
            roots to discover pairs under; a root that cannot be listed is
            skipped and reported as unreadable.
        apply: Write the registries (none while a source could not be listed);
            False (the default) is a dry run returning the same report.
    """
    root = Path(studies_root).expanduser().resolve()
    report = SyncReport(studies_root=str(root), applied=apply)
    now = datetime.now(UTC).isoformat()

    discovered, unreadable = _scan_instruments_detailed(instrument_globs)
    report.unreadable_roots = sorted(set(unreadable))
    # Every study directory already under the root, whether or not discovery
    # found a live pair for it. The root's OWN registry (the corpus study) is
    # deliberately not included: sync derives per-pair studies into children.
    registry_only = sorted(
        d.name for d in _registry_dirs(root) if d.name not in discovered
    )
    report.reconciled_only = list(registry_only)

    for pair, pair_dirs in sorted(
        [*discovered.items(), *((name, []) for name in registry_only)]
    ):
        study_dir = root / pair
        wanted_includes = [str(d / "*") for d in pair_dirs]
        existing = study_path(study_dir).is_file()
        study = load_study(study_dir) if existing else Study(name=pair, created=now)

        new_includes = [g for g in wanted_includes if g not in study.include]
        if new_includes:
            study.include.extend(new_includes)
            report.includes_added[pair] = new_includes

        listed = study_members(study, with_excluded=True)
        members = [m for m in listed if m.excluded_reason is None]
        excluded = {
            m.experiment_dir: m.excluded_reason
            for m in listed
            if m.excluded_reason is not None
        }
        member_dirs = sorted(m.experiment_dir for m in members)
        before = set(study.members_at_last_sync)
        added = sorted(set(member_dirs) - before) if existing else member_dirs
        # A member that left the snapshot is either excluded by the registry
        # (still on disk: `study_members` only lists existing directories) or
        # genuinely gone. Only the second is a question about the share.
        left = sorted(before - set(member_dirs))
        now_excluded = {d: excluded[d] for d in left if d in excluded}
        removed = [d for d in left if d not in excluded]
        if added:
            report.members_added[pair] = added
        if removed:
            report.members_removed[pair] = removed
        if now_excluded:
            report.members_excluded[pair] = now_excluded
        disagreement = axis_disagreement(members)
        if disagreement:
            report.axis_disagreements[pair] = disagreement

        changed = bool(new_includes or added or left)
        if not existing:
            report.created.append(pair)
        elif changed:
            report.updated.append(pair)
        else:
            report.unchanged.append(pair)

        # Nothing is saved while a source could not be read: not the snapshot,
        # and with it not a new registry or a new include either, for EVERY pair,
        # since the gate is report-wide. The snapshot is the only record that
        # those members were ever there, so advancing it past an unmounted share
        # would delete the evidence and make the next sync report nothing at all
        # — a status record quietly outliving its subject ([INV-21]). The report
        # is unaffected: it says what a complete sync would write, and the next
        # sync that can see every source writes it.
        if apply and (changed or not existing) and not report.sources_incomplete:
            study.members_at_last_sync = member_dirs
            study.last_synced = now
            save_study(study_dir, study)

    _grow_corpus(root, discovered, report, apply=apply, now=now)
    return report


def _grow_corpus(
    root: Path,
    discovered: Mapping[str, list[Path]],
    report: SyncReport,
    *,
    apply: bool,
    now: str,
) -> None:
    """Add to the corpus study (the root's own registry, if any) every pair directory
    holding an experiment it does not reach, excluded ones counting as reached.

    The corpus is the union of the pairs, so a pair first seen after the list was last
    edited belongs in it; left out, it is in no include and `study status` has nothing
    to call stale. Only ``include`` grows, as for a pair study. Exclusions
    and notes stay the person's. Nothing is saved while a source could not be
    read; the report still names the globs.
    """
    if not study_path(root).is_file():
        return
    corpus = load_study(root)
    reached = {m.experiment_dir for m in study_members(corpus, with_excluded=True)}
    missing = []
    for pair_dirs in discovered.values():
        for pair_dir in pair_dirs:
            experiments = study_members(
                Study(name="", include=[str(pair_dir / "*")]), with_excluded=True
            )
            if any(m.experiment_dir not in reached for m in experiments):
                missing.append(str(pair_dir / "*"))
    if not missing:
        return
    report.corpus_includes_added = sorted(missing)
    if apply and not report.sources_incomplete:
        corpus.include.extend(report.corpus_includes_added)
        corpus.members_at_last_sync = sorted(
            m.experiment_dir for m in study_members(corpus)
        )
        corpus.last_synced = now
        save_study(root, corpus)


# ---------------------------------------------------------------------------
# Manifest: what an output was built from
# ---------------------------------------------------------------------------


def _sha256_files(files: Iterable[Path]) -> str:
    """Content hash over a file list, in path order, missing files skipped.

    Same shape as ``growth_database._content_sha256``: content, not mtime,
    because a copy through Samba can carry a stale mtime.
    """
    import hashlib

    h = hashlib.sha256()
    for f in sorted(files):
        try:
            h.update(str(f.name).encode())
            h.update(f.read_bytes())
        except OSError:
            continue
    return h.hexdigest()


def _params_sha(exp_dir: Path) -> str:
    from friendchip.runners.growth_database import _params_sha256

    return _params_sha256(_load_config_quiet(exp_dir))


def aggregate_fingerprint(member: Member) -> dict[str, str]:
    """The two hashes `aggregate` depends on for one member.

    Args:
        member: The study member; its analysis root (else
            ``<experiment>/Growth_rates_analysis``) is hashed for the content,
            its config for the parameters.
    """
    exp = Path(member.experiment_dir)
    root = (
        Path(member.analysis_root) if member.analysis_root else exp / ANALYSIS_DIR_NAME
    )
    return {
        "content_sha256": _sha256_files(aggregate_input_files(root)),
        "params_sha256": _params_sha(exp),
    }


def aggregate_input_files(root: Path) -> list[Path]:
    """Every file ``aggregate`` reads for one member: ``AGGREGATE_INPUTS``, the
    scope record and each interface scope's table — the
    aggregate carries those rows under ``scope``, so a rerun that changes only an
    interface table must not leave the study 'current'.

    Also the data_quality verdict, which the aggregate copies into
    ``dq_trustworthy``: unhashed, a re-judged experiment left the CSV CURRENT
    with its old verdict. The warehouse carries the same fix.

    Args:
        root: The member's ``Growth_rates_analysis`` directory. Listed files need
            not exist.
    """
    files = [root / n for n in AGGREGATE_INPUTS]
    files.append(root / SCOPE_RECORD_NAME)
    files.append(data_quality_verdict(root))
    files += [
        growth_data_csv(root, s) for s in scopes_available(root) if s != WHOLE_CHAMBER
    ]
    # The time course written beside the CSV (`unified_growth_time.parquet`):
    # the whole chamber's `growth_time_analysis` tables and the clock,
    # only of the splits the member's config declares, as the aggregate reads
    # them.
    from friendchip.io.frame_times import FRAME_TIMES_NAME
    from friendchip.runners._helpers import growth_time_files, member_tiff_root

    time_files, _stale = growth_time_files(
        root, WHOLE_CHAMBER, _load_config_quiet(root.parent)
    )
    files += [p for _split, p in time_files]
    # Under the member's own TIFF root (`paths.tiff_directory`), the file the
    # aggregate's clock reads.
    files.append(member_tiff_root(root.parent) / FRAME_TIMES_NAME)
    return files


def database_fingerprint(member: Member) -> dict[str, str]:
    """The three hashes `growth-database` depends on for one member.

    The third, ``ingest_params_sha256``, covers the config values the ingest
    reads that are no part of an experiment's identity (the dose splits), so
    ``params_sha256`` and with it ``experiment_id`` stay as they were.

    Args:
        member: The study member; every file the warehouse ingests from its
            analysis root (else ``<experiment>/Growth_rates_analysis``) is hashed
            for the content, its config for the parameters.
    """
    from friendchip.runners.growth_database import (
        _candidate_files,
        _content_sha256,
        _ingest_params_sha256,
    )

    exp = Path(member.experiment_dir)
    root = (
        Path(member.analysis_root) if member.analysis_root else exp / ANALYSIS_DIR_NAME
    )
    return {
        "content_sha256": _content_sha256(_candidate_files(root), root=root),
        "params_sha256": _params_sha(exp),
        "ingest_params_sha256": _ingest_params_sha256(_load_config_quiet(exp)),
    }


_FINGERPRINTS = {
    "unified_growth_data.csv": aggregate_fingerprint,
    "growth_database.duckdb": database_fingerprint,
}


def manifest_path(study_dir: str | Path) -> Path:
    return Path(study_dir).expanduser().resolve() / STUDY_MANIFEST_FILENAME


def load_manifest(study_dir: str | Path) -> dict[str, Any]:
    path = manifest_path(study_dir)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        logger.warning("Study manifest unreadable at %s: %s", path, exc)
        return {}
    return raw if isinstance(raw, Mapping) else {}


def output_kind(output_name: str) -> str:
    """Which fingerprint an output's name implies: ``database`` or ``aggregate``.

    The KIND decides which files a member is hashed over, and it used to be
    carried only by the two default basenames. ``--out S/custom.duckdb`` then
    fell through to the aggregate fingerprint — the wrong inputs entirely — so
    the suffix is consulted before giving up.

    Args:
        output_name: The output's file name as recorded in the manifest (one of
            the two default names, or a custom one; a ``.duckdb`` suffix means
            ``database``, anything else ``aggregate``).
    """
    if output_name in _FINGERPRINTS:
        return (
            "database" if _FINGERPRINTS[output_name] is database_fingerprint
            else "aggregate"
        )
    return "database" if output_name.lower().endswith(".duckdb") else "aggregate"


_KIND_FINGERPRINTS = {
    "aggregate": aggregate_fingerprint,
    "database": database_fingerprint,
}


def record_output(
    study_dir: str | Path,
    output_name: str,
    members: Iterable[Member],
    *,
    fingerprints: Mapping[str, Mapping[str, str]] | None = None,
    output_path: str | Path | None = None,
) -> Path:
    """Write (or update) the study manifest entry for one output.

    ``fingerprints`` lets the builder pass hashes it already computed (the
    database ingests every file anyway); otherwise they are derived here with the
    output's own fingerprint function. Only members with an analysis root are
    recorded — an unanalysed member contributed nothing, and `study_status`
    reports it under "not analysed" from the registry, not from here.

    ``output_path`` is WHERE that output was written, and it exists because the
    name alone is ambiguous. ``--out /elsewhere/<default name>``
    records under the default basename, so without the path it overwrote the
    study's own entry and `study_status` would then certify an OLDER file
    sitting in the study directory as CURRENT, on the strength of a build that
    never touched it. Stored relative to the study directory when it is inside
    one — a study is copied between machines, and an absolute path does not
    survive that. Omitted only by a caller with no path to give; `study_status`
    treats an entry without one as legacy and keeps the old name-only reading.

    Args:
        study_dir: The study directory whose ``_study_manifest.json`` is updated.
        output_name: The output's name, the key of its manifest entry; it also
            picks the fingerprint kind (see ``output_kind``).
        members: The members the output was built from; excluded and unanalysed
            ones are not recorded.
        fingerprints: Hashes already computed, keyed by experiment directory; a
            member missing from it (or None) is fingerprinted here.
        output_path: Where the output was actually written; None records no
            path (legacy name-only reading).
    """
    fp_fn = _KIND_FINGERPRINTS[output_kind(output_name)]
    entries: dict[str, Any] = {}
    for m in members:
        if m.analysis_root is None or m.excluded_reason is not None:
            continue
        fp = (fingerprints or {}).get(m.experiment_dir) or fp_fn(m)
        entries[m.experiment_dir] = {
            "date": m.date,
            "strain_condition": m.strain_condition,
            "microscope": m.microscope,
            "axis": m.axis,
            "analysis_root": m.analysis_root,
            **fp,
        }
    sdir = Path(study_dir).expanduser().resolve()
    manifest = dict(load_manifest(study_dir))
    manifest["manifest_schema"] = 1
    outputs = dict(manifest.get("outputs") or {})
    entry: dict[str, Any] = {
        "written": datetime.now(UTC).isoformat(),
        "kind": output_kind(output_name),
        "members": entries,
    }
    if output_path is not None:
        resolved = Path(output_path).expanduser().resolve()
        entry["path"] = (
            str(resolved.relative_to(sdir)) if resolved.is_relative_to(sdir)
            else str(resolved)
        )
    outputs[output_name] = entry
    manifest["outputs"] = outputs
    path = manifest_path(study_dir)
    save_json_atomic(path, manifest)
    return path


# ---------------------------------------------------------------------------
# Status: does what is on disk still match what the outputs were built from?
# ---------------------------------------------------------------------------


@dataclass
class OutputStatus:
    output: str
    exists: bool
    recorded: bool  # a manifest entry exists for it
    written: str = ""
    current: list[str] = field(default_factory=list)
    stale_content: list[str] = field(default_factory=list)
    stale_params: list[str] = field(default_factory=list)
    #: A warehouse member whose ingest-only settings (the dose splits) differ from
    #: the build, or whose record predates that digest and cannot say.
    stale_ingest: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # recorded; no longer analysed, or no longer a member
    new: list[str] = field(default_factory=list)  # member with analysis, not recorded
    #: Where the recorded build was written, when the entry says AND it is not
    #: the file in the study directory — i.e. when the record cannot speak for
    #: what is there. Empty in the ordinary case.
    recorded_elsewhere: str = ""

    @property
    def verdict(self) -> str:
        if not self.exists:
            return "absent"
        # A record for a DIFFERENT file says nothing about this one. Treating it
        # as this file's provenance let a build written outside the study
        # certify an older output inside it as CURRENT.
        if not self.recorded or self.recorded_elsewhere:
            return "unregistered"
        if (
            self.stale_content or self.stale_params or self.stale_ingest
            or self.missing or self.new
        ):
            return "stale"
        return "current"


@dataclass
class StudyStatus:
    study_dir: str
    name: str
    members: list[Member]
    outputs: list[OutputStatus]
    axis_disagreement: dict[str, list[str]]

    @property
    def not_analysed(self) -> list[Member]:
        return [
            m
            for m in self.members
            if m.analysis_root is None and m.excluded_reason is None
        ]


def study_status(study_dir: str | Path) -> StudyStatus:
    """Re-derive every member's fingerprint and compare with the manifest.

    Reads the files each output depends on, so on the share it costs a few
    seconds per member; that is the price of an answer that cannot be stale.

    Args:
        study_dir: The study directory (its registry and ``_study_manifest.json``
            are read; nothing is written).
    """
    sdir = Path(study_dir).expanduser().resolve()
    study = load_study(sdir)
    members = study_members(study, with_excluded=True)
    manifest = load_manifest(sdir)
    outputs_recorded = manifest.get("outputs") or {}
    analysed = {
        m.experiment_dir: m
        for m in members
        if m.analysis_root is not None and m.excluded_reason is None
    }

    outputs: list[OutputStatus] = []
    # The two defaults ALWAYS, plus whatever else has been recorded. Looping the
    # defaults alone meant a custom `--out` name wrote a manifest entry that
    # status never examined, so no source change could ever make that output
    # read stale — a registered output with no way to be wrong.
    for name in sorted({*_FINGERPRINTS, *outputs_recorded}):
        entry = outputs_recorded.get(name)
        # The recorded kind wins over one guessed from the name: the builder
        # knew. A legacy entry that recorded none falls back to the name, which
        # is what it was built under.
        kind = str((entry or {}).get("kind") or "") if isinstance(entry, Mapping) else ""
        fp_fn = _KIND_FINGERPRINTS.get(kind) or _KIND_FINGERPRINTS[output_kind(name)]
        st = OutputStatus(
            output=name,
            exists=(sdir / name).is_file(),
            recorded=isinstance(entry, Mapping),
            written=str((entry or {}).get("written") or "")
            if isinstance(entry, Mapping)
            else "",
        )
        if isinstance(entry, Mapping) and entry.get("path"):
            # An entry written before `path` existed has none and stays on the
            # old name-only reading: every such build went to the study dir,
            # because nothing else was expressible then.
            recorded_path = Path(str(entry["path"]))
            resolved = (
                recorded_path if recorded_path.is_absolute() else sdir / recorded_path
            )
            if resolved.resolve() != (sdir / name).resolve():
                st.recorded_elsewhere = str(resolved)
        if not st.exists or not st.recorded or st.recorded_elsewhere:
            outputs.append(st)
            continue
        recorded_members = dict((entry or {}).get("members") or {})
        for exp_dir, rec in recorded_members.items():
            m = analysed.get(exp_dir)
            if m is None:
                st.missing.append(exp_dir)
                continue
            fp = fp_fn(m)
            if fp["content_sha256"] != rec.get("content_sha256"):
                st.stale_content.append(exp_dir)
            elif fp["params_sha256"] != rec.get("params_sha256"):
                st.stale_params.append(exp_dir)
            elif (
                "ingest_params_sha256" in fp
                and fp["ingest_params_sha256"] != rec.get("ingest_params_sha256")
            ):
                # Only a warehouse fingerprint carries it. A record written
                # before the digest existed has none, and reads stale once: it
                # cannot say which dose splits it was built with.
                st.stale_ingest.append(exp_dir)
            else:
                st.current.append(exp_dir)
        st.new = sorted(set(analysed) - set(recorded_members))
        outputs.append(st)

    return StudyStatus(
        study_dir=str(sdir),
        name=study.name,
        members=members,
        outputs=outputs,
        axis_disagreement=axis_disagreement(members),
    )
