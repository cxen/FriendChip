"""What the public copy of FriendChip leaves out, and how to tell which tree this is.

The public copy is this repository with the maintainer's files removed and
tracker ids stripped, built by the maintainers' release script. This file ships
in it, so the list of what was left out travels with the copy: ``smoke_test.py``
reads it to check that a public copy carries none of those paths, and the
maintainers' release script and tests read the same list, so they cannot
disagree. Standard library only: it is loaded by file path, never imported as a
package.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: The maintainer-only scripts no name prefix below marks, each listed by path: the
#: test suite's own tools (the fast tier's selector, its module-cost table builder
#: and the test counter), which do nothing without the suite
#: (user 2026-12-01), and the experiment-summary builder, which keys its
#: workbook by the lab's microscope models (user 2026-12-01).
MAINTAINER_SCRIPTS = (
    "scripts/select_tests.py",
    "scripts/module_seconds.py",
    "scripts/count_tests.py",
    "scripts/build_experiment_summary.py",
)

#: What the public copy leaves out (user, 2026-08-26, 2026-11-14 and 2026-11-22):
#: the maintainer's agent files at the root, the agent and tracker directories,
#: every file under ``docs/``, the wiki-maintenance page, the test suite (the
#: public copy ships ``scripts/smoke_test.py`` instead; user 2026-11-16),
#: and the maintainer-only scripts: the release script, the audits, the one-off
#: migrations and backfills, the preprint's validation scripts, and the lab book's
#: cross-check, which reads the lab's own notes, the templates the
#: release script writes over the copy's workflows, and
#: :data:`MAINTAINER_SCRIPTS`. Every other script ships. Each entry is a path
#: relative to the repo root; a directory goes with everything under it.
DEV_ONLY_PATHS = (
    "CLAUDE.md",  # dev-doc-exempt: the list of what the public copy leaves out
    "PLAN.md",  # dev-doc-exempt: the list of what the public copy leaves out
    "AGENTS.md",  # dev-doc-exempt: the list of what the public copy leaves out
    ".claude",
    ".beads",
    ".codex",
    ".cursor",
    ".git-blame-ignore-revs",
    "docs",
    "wiki/Maintaining-the-Wiki.md",  # dev-doc-exempt: the list of what the public copy leaves out
    "tests",
    "scripts/release.py",
    "scripts/release_public",
    "scripts/audit_factor_leakage.py",
    "scripts/audit_notebook_charts.py",
    "scripts/audit_output_tree.py",
    "scripts/migrate_chamber_names.py",
    "scripts/migrate_radius_movies.py",
    "scripts/backfill_absolute_frames.py",
    "scripts/backfill_lineage_manifest_counts.py",
    "scripts/validation",
    "scripts/crosscheck_labbook.py",
    *MAINTAINER_SCRIPTS,
)

#: The name prefixes of the maintainer-only scripts: a new script named so is
#: dropped too, and the maintainers' tests fail until it is listed above.
MAINTAINER_SCRIPT_PREFIXES = ("release", "audit_", "migrate_", "backfill_", "crosscheck_")

#: The pixi tasks the public copy leaves out, with the comment block above each:
#: they run the test suite or the release script, neither of which ships.
DEV_ONLY_TASKS = (
    "test",
    "test-fast",
    "test-serial",
    "test-count",
    "release-check",
    "release-bump",
)

#: A wiki line carrying this text links the wiki-maintenance page, and the public
#: copy drops the line with the page.
DEV_ONLY_LINK_MARK = "the public build drops it and this link"


def is_dev_only(rel: str) -> bool:
    """Whether the repo-relative path ``rel`` is one the public copy leaves out.

    Args:
        rel: A path relative to the repo root, ``/``-separated.
    """
    rel = rel.strip("/")
    return any(rel == p or rel.startswith(p + "/") for p in DEV_ONLY_PATHS)


def is_public_copy(root: Path = ROOT) -> bool:
    """Whether ``root`` is the public copy: the tracker directory is gone.

    The one test every skip of a dev-only file keys on. A check that skipped
    whenever the file it reads is absent would turn a file deleted by mistake in
    the maintainers' checkout into a silent skip; keyed on this, it stays strict.

    Args:
        root: The tree to ask about.
    """
    return not (root / ".beads").exists()


def present_dev_only_paths(root: Path = ROOT) -> list[str]:
    """The entries of :data:`DEV_ONLY_PATHS` that exist under ``root``: none in a
    public copy.

    Args:
        root: The tree to look in.
    """
    return [rel for rel in DEV_ONLY_PATHS if (root / rel).exists()]


def drop_dev_only_tasks(text: str) -> str:
    """``pixi.toml``'s text without the :data:`DEV_ONLY_TASKS` lines and the
    comment lines directly above each.

    Args:
        text: The manifest's text.
    """
    lines = text.splitlines(keepends=True)
    keep = [True] * len(lines)
    for i, line in enumerate(lines):
        name = line.split("=", 1)[0].strip()
        if "=" not in line or line.startswith((" ", "\t", "#")) or name not in DEV_ONLY_TASKS:
            continue
        keep[i] = False
        j = i - 1
        while j >= 0 and lines[j].lstrip().startswith("#"):
            keep[j] = False
            j -= 1
    return "".join(line for line, kept in zip(lines, keep, strict=True) if kept)


def task_commands(text: str) -> dict[str, str]:
    """Every pixi task's command in a manifest's text, keyed ``<table>.<task>``.

    Args:
        text: The manifest's text.
    """
    data = tomllib.loads(text)
    tables = {"tasks": data.get("tasks", {})}
    for name, feature in data.get("feature", {}).items():
        tables[f"feature.{name}.tasks"] = feature.get("tasks", {})
    commands = {}
    for table, tasks in tables.items():
        for task, spec in tasks.items():
            cmd = spec.get("cmd", "") if isinstance(spec, dict) else spec
            commands[f"{table}.{task}"] = cmd if isinstance(cmd, str) else " ".join(cmd)
    return commands
