"""PreToolUse / PostToolUse(Read|Bash|Skill): no interpreting before the system description.

Refuses a Read that opens, or a Bash command that names, an experiment's ANALYSIS
OUTPUTS until the user's system description (``lab-biology.md``) has been read in
this session. PostToolUse records that read, and only once it has succeeded.

Why a gate and not a sentence in the skill: the FriendChip author's own repository
carries this rule as a hook because an agent holding the rule in bold still skipped
the description, having filed its task as data processing, and wrote a confidently
backwards conclusion. "Read the biology first" only fires once you notice you are
interpreting; a tool refusal fires either way.

What clears it, once per session: a successful Read (or a whole-file ``cat``) of a
file named ``lab-biology.md``, or of a ``lab-biology`` skill's ``SKILL.md``, or
loading a skill named ``lab-biology`` with the Skill tool. A search or a listing
that merely names the file does not.

Scope: interpretation-bearing outputs, recognised by the names in
``OUTPUT_PATTERNS`` anywhere in a path (growth tables, the aggregate's
``unified_growth_data.csv``, ``Growth_rates_analysis`` and the analysis directory
names, lineage tables, ``proximity_strack.csv``, the data_quality verdict, the
aggregate's ``unified_growth_time.parquet``, any file ending ``.duckdb``, since a
warehouse takes whatever name ``--out`` gives it). Other names are not matched: the
lineage directory's HDF5 files.
A Read is matched on its path; a source or doc file (``SOURCE_SUFFIXES``) is never
gated. A Bash command is matched on its PATH-LIKE words only, minus those ending
in a source suffix: a word holding a slash is matched like a Read's path, and a
word without one only against the output FILE names (``OUTPUT_FILES``), never the
directory names, which are also the stages' names. Words end at whitespace, shell
operators, quotes, parentheses and ``=``. So running a stage by name (``friendchip
growth_significance``, ``batch``/``plan`` with it, its ``--help``) or a ``grep``
for an analysis name is not refused, while ``cat``, ``ls`` or ``cd`` of a path
under ``Growth_rates_analysis/``, ``head growth_data.csv`` and ``--out
study.duckdb`` are.

The working directory counts too: a RELATIVE file-like word (one holding a slash,
a file extension or a glob character, and not an option or a URL) is also matched
after joining it to the directory the command runs in, which is the payload's
``cwd`` moved by each ``cd`` / ``pushd`` that precedes the word in the command. So
``cat anova.csv`` run from inside an analysis directory, and ``cd significance &&
head x.csv``, are refused, while ``cat ../../friendchip_config.json`` from there,
which leaves the directory, is not. A ``cd`` whose target cannot be read off the
command (``~``, a variable, ``-``) counts as leaving. Strings only: nothing is
looked up on disk.

Known gaps, left open: a directory named without a slash and not entered (``ls
Growth_rates_analysis``); from inside an analysis directory a bare listing
(``ls``), a name with no extension and a recursive read of ``.``; a glob,
variable or spliced quote that hides the name. TIFFs, masks and configs are
plumbing and are never gated.

Stdlib only; any failure to parse the payload allows the call (a hook must never
wedge a session). Marker: ``$TMPDIR/friendchip-plugin-system-read-<session>``.
"""

import contextlib
import json
import os
import posixpath
import re
import sys
import tempfile
from pathlib import Path

DESCRIPTION_NAME = "lab-biology.md"

#: Interpretation-bearing outputs: what a sentence about the biology is drawn from.
#: ``OUTPUT_FILES`` are file names; ``_OUTPUT_DIRS`` are directory names, which
#: the analysis stages share, so a Bash word counts for one only as part of a path.
_OUTPUT_FILES = (
    r"growth_data[^/\s]*\.csv|track_output_strack|data_quality_verdict"
    r"|[^/\s]\.duckdb(?![\w.])|unified_growth_data|unified_growth_time"
    r"|proximity_strack"
)
_OUTPUT_DIRS = (
    r"Growth_rates_analysis|time_analysis|radius_analysis|depth_analysis"
    r"|single_cell|lineage_selection|interaction_model|significance"
)
OUTPUT_FILES = re.compile(_OUTPUT_FILES)
OUTPUT_PATTERNS = re.compile(_OUTPUT_FILES + "|" + _OUTPUT_DIRS)

#: Where a Bash word ends. Braces and commas stay inside a word, so a brace
#: expansion over a path is still one path.
_WORD_BREAK = re.compile(r"""[\s;|&<>()'"`=]+""")

#: Source and documentation are not output, though they share the analyses' names.
SOURCE_SUFFIXES = (
    ".py",
    ".sh",
    ".js",
    ".ts",
    ".md",
    ".toml",
    ".html",
    ".css",
    ".yml",
    ".yaml",
)
_SOURCE_WORD = re.compile(
    r"""[^\s;|&<>]*\.(?:py|sh|js|ts|md|toml|html|css|ya?ml)["']?(?::\d+)*(?=[\s;|&<>)]|$)"""
)

#: Where one simple command ends, for following ``cd`` through a command line.
_COMMAND_BREAK = re.compile(r"[;|&\n()`]+")
_CD = re.compile(r"""^\s*(?:cd|pushd)\b\s*(?:"([^"]*)"|'([^']*)'|(\S*))""")

#: A relative word that can name a file: it holds a slash, a glob character or
#: a file extension. An option, a URL and an absolute, home or variable path
#: are not resolved against the working directory.
_FILE_LIKE = re.compile(r"[/*?\[]|[^.]\.[A-Za-z]")
_NOT_RELATIVE = re.compile(r"^[-/~$]|://")

_CAT_OF_DESCRIPTION = re.compile(
    r"""^\s*cat\s+["']?([^\s;|&]*(?:lab-biology\.md|lab-biology/SKILL\.md))["']?\s*$"""
)


def _marker(session_id: str) -> Path:
    return Path(tempfile.gettempdir()) / f"friendchip-plugin-system-read-{session_id}"


def _is_description(path: str) -> bool:
    p = path.replace("\\", "/")
    return (
        p.endswith("/" + DESCRIPTION_NAME)
        or p == DESCRIPTION_NAME
        or p.endswith("lab-biology/SKILL.md")
    )


def nearest_description(start: Path) -> Path | None:
    """The nearest ``lab-biology.md`` at or above ``start`` (never below it)."""
    for d in (start, *start.parents):
        candidate = d / DESCRIPTION_NAME
        if candidate.is_file():
            return candidate
    return None


def _acknowledge(tool: str, subject: str, cwd: str, marker: Path) -> None:
    if tool == "Read":
        path = Path(subject) if os.path.isabs(subject) else Path(cwd) / subject
        ok = _is_description(subject) and path.is_file()
    elif tool == "Skill":
        ok = subject == "lab-biology" or subject.endswith(":lab-biology")
    else:  # Bash: a plain whole-file cat of it, alone
        ok = bool(_CAT_OF_DESCRIPTION.match(subject))
    if ok:
        with contextlib.suppress(OSError):
            marker.touch()


def _after_cd(cwd: str, target: str) -> str:
    """The working directory after ``cd target``; "" when it cannot be known."""
    if not target or _NOT_RELATIVE.match(target):
        return target if target.startswith("/") else ""
    return posixpath.normpath(posixpath.join(cwd, target)) if cwd else ""


def _gated(tool: str, subject: str, cwd: str = "") -> bool:
    if tool == "Read":
        if subject.endswith(SOURCE_SUFFIXES):
            return False
        return bool(OUTPUT_PATTERNS.search(subject))
    cwd = cwd.replace("\\", "/")
    for command in _COMMAND_BREAK.split(_SOURCE_WORD.sub("", subject)):
        moved = _CD.match(command)
        for word in _WORD_BREAK.split(command):
            names = OUTPUT_PATTERNS if "/" in word else OUTPUT_FILES
            if names.search(word):
                return True
            if moved or not cwd or not OUTPUT_PATTERNS.search(cwd):
                continue
            if _NOT_RELATIVE.search(word) or not _FILE_LIKE.search(word):
                continue
            if OUTPUT_PATTERNS.search(posixpath.normpath(posixpath.join(cwd, word))):
                return True
        if moved:
            cwd = _after_cd(cwd, next((g for g in moved.groups() if g), ""))
    return False


def _refusal(tool: str, subject: str, cwd: str) -> dict:
    base = Path(cwd)
    if tool == "Read":
        target = Path(subject) if os.path.isabs(subject) else base / subject
        base = target.parent
    found = nearest_description(base)
    if found is not None:
        how = (
            f"Read the user's system description first, all of it: {found}\n"
            "then retry. If this is plumbing rather than interpretation, that one "
            "Read still clears the gate for the whole session."
        )
    else:
        how = (
            "No system description (lab-biology.md) was found at or above "
            f"{base}. Before interpreting anything, offer to write one with the "
            "user (the friendchip skill's references/system-description.md). "
            "If they point you to one elsewhere, Read it. If they decline, they "
            "can say so in a lab-biology.md of their own, which you then Read. "
            "Nothing else clears this gate; do not route around it."
        )
    if tool == "Read":
        what = "This opens interpretation-bearing FriendChip output:\n  "
    else:
        what = (
            "This command names interpretation-bearing FriendChip output (a "
            "command is matched on its path-like words: a path under an "
            "analysis directory, an output file's name, or a file named from "
            "inside an analysis directory):\n  "
        )
    reason = (
        what
        + subject
        + "\n\nWhat these numbers mean depends on the user's experimental system "
        "(which channel is which strain, what each time segment is, which way an "
        "effect is expected to go), and that cannot be read off strain, medium, split "
        "or folder names.\n\n" + how
    )
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        tool = payload.get("tool_name") or ""
        event = payload.get("hook_event_name") or "PreToolUse"
        session = str(payload.get("session_id") or "nosession")
        cwd = payload.get("cwd") or os.getcwd()
        tool_input = payload.get("tool_input") or {}
        key = {"Read": "file_path", "Bash": "command", "Skill": "skill"}.get(tool)
        subject = str(tool_input.get(key) or "") if key else ""
    except (ValueError, AttributeError, TypeError):
        return 0
    if not subject:
        return 0
    marker = _marker(session)
    if event == "PostToolUse":
        _acknowledge(tool, subject, cwd, marker)
        return 0
    if tool == "Skill" or marker.exists():
        return 0
    if tool == "Read" and _is_description(subject):
        return 0
    if not _gated(tool, subject, cwd):
        return 0
    json.dump(_refusal(tool, subject, cwd), sys.stdout)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
