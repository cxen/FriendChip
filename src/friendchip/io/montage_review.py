"""The record that someone LOOKED at an experiment's data_quality montage ([INV-26]).

``data_quality``'s verdict certifies the tables against the segmentation, not
against the cells: two unrelated cells merged and split again make a valid,
mass-conserving "division" that passes every check. So a newly processed
experiment is done only after its montage strips have been looked at. That rule
lived in an open standing-procedure bead and then as a written rule, and a
written rule is skipped once nobody remembers it. This module makes the
look a record that ``friendchip status`` can ask about.

* **What needs a review** is declared by the artifact: ``data_quality`` writes
  ``review_rule = INV-26`` into every montage-index row. An index without that
  column was drawn before the rule, and counts as **checked**: the corpus
  processed before it was looked at under the standing procedure, so it
  does not turn ``status`` into noise (user, 2026-10-25). Nothing is written
  into those experiments; the state is read off the index.
* **The review** is ``_montage_review.json`` in ``whole_chamber/data_quality/``:
  who, when, one verdict per strip (``artefact`` / ``real`` / ``unsure``, every
  strip, user 2026-10-25), and the sha256 of each montage index it covered. A
  re-run of ``data_quality`` that draws other strips changes an index, so the
  review goes **stale**, never silently carries over.
* **The sheet** ``montage_review.csv`` beside it is what a person fills in; the
  record is only written from a sheet that gives every current strip a verdict.

Stdlib only: ``friendchip status`` imports this, and the CLI's import cost is
pinned by the maintainers' test suite.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from friendchip.io.scopes import data_quality_verdict

#: The tag ``data_quality`` writes into each montage-index row (column
#: ``REVIEW_RULE_COLUMN``) to say "this index needs a recorded look".
MONTAGE_REVIEW_RULE = "INV-26"
REVIEW_RULE_COLUMN = "review_rule"

#: The montage indexes ``data_quality`` writes, one per split directory (or one
#: at the root of an unsplit experiment).
MONTAGE_INDEX_GLOB = "data_quality_montage_index*.csv"

REVIEW_RECORD_NAME = "_montage_review.json"
REVIEW_SHEET_NAME = "montage_review.csv"
REVIEW_SCHEMA = 1

VERDICTS = ("artefact", "real", "unsure")

#: What a reviewer does, in the words the command prints (listing and --help) and
#: the wiki page repeats; the maintainers' test suite holds the page to it.
REVIEW_GUIDE = (
    "Each strip follows one tracked cell over a few frames: its outline in green,\n"
    "its area above each frame. The strips are the cells with the most extreme\n"
    "growth rates, where a segmentation or tracking error hides best.\n"
    "For each strip, ask: does the outlined object do what its growth rate says?"
)

#: One line per verdict: when to write it.
VERDICT_MEANINGS = {
    "real": "one cell, outlined well in every frame, growing (or not) as its rate says",
    "artefact": (
        "the outline is wrong: it jumps to a neighbour, covers two cells end to end, "
        "sits on a bright gap or the chamber edge, or covers only part of a cell"
    ),
    "unsure": "you cannot tell from these frames",
}


def strip_hint(strip: Mapping[str, Any], fastest: bool) -> str:
    """What to look for in one strip, from why it was drawn.

    The montage draws the fastest and slowest growth, divided tracks, flagged
    ones, and segments after an area jump; each fails in its own way.

    Args:
        strip: One strip (`montage_strips` row: ``growth``, ``segment_index``,
            ``divided``, ``flagged``).
        fastest: Whether its growth is in the upper half of its index's strips.
    """
    hints = []
    if str(strip.get("segment_index") or "0") not in ("", "0"):
        hints.append("after a sudden area jump: does the outline now cover two cells "
                     "end to end?")
    if str(strip.get("flagged", "")).lower() == "true":
        hints.append("flagged by a QC rule: read its note")
    if str(strip.get("divided", "")).lower() == "true":
        hints.append("it divided: are the daughters this cell's halves, not two cells "
                     "that merged and split?")
    try:
        growth = float(strip.get("growth") or "nan")
    except ValueError:
        growth = float("nan")
    if growth == growth:  # not NaN
        if growth <= 0:
            hints.append("shrinking or flat: two cells merged, or the outline shrinking "
                         "back onto one?")
        elif fastest:
            hints.append("among the fastest: one cell lengthening, or the outline "
                         "stretching onto a neighbour?")
        else:
            hints.append("among the slowest: a real slow cell, or a fragment / gap "
                         "outlined?")
    return "; ".join(hints)


def with_hints(strips: list[dict[str, str]]) -> list[dict[str, str]]:
    """*strips* with a ``look_for`` hint each (`strip_hint`), ranked within its index.

    Args:
        strips: `montage_strips` rows.
    """
    by_index: dict[tuple[str, str], list[float]] = {}
    for s in strips:
        try:
            by_index.setdefault((s["split"], s["channel"]), []).append(float(s["growth"]))
        except (KeyError, TypeError, ValueError):
            continue
    out = []
    for s in strips:
        rates = sorted(by_index.get((s.get("split", ""), s.get("channel", "")), []))
        median = rates[len(rates) // 2] if rates else 0.0
        try:
            fastest = float(s.get("growth") or "nan") >= median
        except ValueError:
            fastest = False
        out.append({**s, "look_for": strip_hint(s, fastest)})
    return out

#: ``review_state(...)["state"]`` values.
STATE_NO_MONTAGE = "no_montage"  # nothing drawn (not run, test mode, n_tracks 0)
STATE_CHECKED = "checked"  # drawn before the rule: counts as looked at (user)
STATE_NOT_REVIEWED = "not_reviewed"
STATE_STALE = "stale"  # reviewed, but the strips have changed since
STATE_REVIEWED = "reviewed"

#: The states ``friendchip status`` warns about.
NEEDS_LOOK = (STATE_NOT_REVIEWED, STATE_STALE)

_SHEET_FIELDS = (
    "file",
    "split",
    "channel",
    "pos",
    "trackID",
    # The jump-gate segment the strip shows: 0 up to the first jump, k after the
    # k-th. Blank in an index drawn before segments were.
    "segment_index",
    "growth",
    "growth_source",
    "divided",
    "flagged",
    # What to look for in this strip, from why it was drawn (`strip_hint`).
    "look_for",
    "verdict",
    "note",
)


#: ``runners._helpers.ANALYSIS_DIR_NAME``, spelled here because that package
#: imports numpy and ``status`` must not (held equal by ``MontageReviewTests``).
ANALYSIS_DIR_NAME = "Growth_rates_analysis"


def data_quality_dir(source_dir: Path) -> Path:
    """``<experiment>/Growth_rates_analysis/whole_chamber/data_quality/``.

    Args:
        source_dir: The experiment's source directory (``paths.source_directory``).
    """
    return data_quality_verdict(Path(source_dir) / ANALYSIS_DIR_NAME).parent


def montage_indexes(dq_dir: Path) -> dict[str, Path]:
    """``{path relative to dq_dir: path}`` of every montage index, root and
    split directories (one level, as ``split_output_dir`` writes them).

    Args:
        dq_dir: The whole-chamber ``data_quality/`` directory (`data_quality_dir`).
    """
    found = [*dq_dir.glob(MONTAGE_INDEX_GLOB), *dq_dir.glob(f"*/{MONTAGE_INDEX_GLOB}")]
    return {p.relative_to(dq_dir).as_posix(): p for p in sorted(found) if p.is_file()}


def _read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [dict(row) for row in csv.DictReader(fh)]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def montage_strips(dq_dir: Path) -> list[dict[str, str]]:
    """Every drawn strip of every index that carries the review rule.

    ``file`` is relative to ``dq_dir`` (the index's own ``file`` is relative to
    its split directory). A row with an empty ``file`` names a channel that got
    no strip and is not something to look at.

    Args:
        dq_dir: The whole-chamber ``data_quality/`` directory. An index without
            the ``review_rule`` column contributes no strips.
    """
    strips: list[dict[str, str]] = []
    for rel, path in montage_indexes(dq_dir).items():
        rows = _read_rows(path)
        if not any(r.get(REVIEW_RULE_COLUMN) == MONTAGE_REVIEW_RULE for r in rows):
            continue
        split = str(Path(rel).parent) if Path(rel).parent != Path(".") else ""
        for row in rows:
            if not row.get("file"):
                continue
            strips.append(
                {
                    **{
                        k: row.get(k, "")
                        for k in _SHEET_FIELDS
                        if k not in ("verdict", "note", "look_for")
                    },
                    "file": (Path(rel).parent / row["file"]).as_posix(),
                    "split": split,
                }
            )
    return strips


def _ruled_indexes(dq_dir: Path) -> tuple[dict[str, Path], bool]:
    """``(indexes carrying the rule, any index at all)``."""
    every = montage_indexes(dq_dir)
    ruled = {
        rel: p
        for rel, p in every.items()
        if any(r.get(REVIEW_RULE_COLUMN) == MONTAGE_REVIEW_RULE for r in _read_rows(p))
    }
    return ruled, bool(every)


def read_review(dq_dir: Path) -> dict[str, Any] | None:
    path = dq_dir / REVIEW_RECORD_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, Mapping) else None


def review_state(source_dir: Path) -> dict[str, Any]:
    """Whether this experiment's montage has a current recorded look.

    ``{"state", "n_strips", "reviewer", "reviewed_at", "counts", "changed",
    "record", "sheet"}``; ``changed`` names the indexes that differ from the
    ones the review covered (added, removed or rewritten).

    Args:
        source_dir: The experiment's source directory; its ``data_quality/``
            indexes and ``_montage_review.json`` are read, nothing is written.
    """
    dq_dir = data_quality_dir(source_dir)
    out: dict[str, Any] = {
        "state": STATE_NO_MONTAGE,
        "n_strips": 0,
        "reviewer": None,
        "reviewed_at": None,
        "counts": {},
        "changed": [],
        "record": str(dq_dir / REVIEW_RECORD_NAME),
        "sheet": str(dq_dir / REVIEW_SHEET_NAME),
    }
    try:
        ruled, any_index = _ruled_indexes(dq_dir)
        if not ruled:
            out["state"] = STATE_CHECKED if any_index else STATE_NO_MONTAGE
            return out
        out["n_strips"] = len(montage_strips(dq_dir))
        if not out["n_strips"]:
            return out  # every channel's row says why it drew nothing
        current = {rel: _sha256(p) for rel, p in ruled.items()}
    except (OSError, csv.Error, UnicodeDecodeError):
        # status must never fail on a half-written or unreadable index; an
        # unreadable montage is one nobody has reviewed.
        out["state"] = STATE_NOT_REVIEWED
        return out
    record = read_review(dq_dir)
    if record is None:
        out["state"] = STATE_NOT_REVIEWED
        return out
    raw = record.get("indexes")
    covered: dict[str, Any] = dict(raw) if isinstance(raw, Mapping) else {}
    out["reviewer"] = record.get("reviewer")
    out["reviewed_at"] = record.get("reviewed_at")
    out["counts"] = dict(record.get("counts") or {})
    out["changed"] = sorted(
        rel
        for rel in set(current) | set(covered)
        if current.get(rel) != covered.get(rel)
    )
    out["state"] = STATE_STALE if out["changed"] else STATE_REVIEWED
    return out


def write_sheet(source_dir: Path, *, overwrite: bool = False) -> tuple[Path, int]:
    """Write ``montage_review.csv``: one row per current strip, verdict blank.

    Refuses to overwrite a sheet that already holds a verdict unless ``overwrite``
    (it is someone's half-done look). Returns ``(path, n_strips)``.

    Args:
        source_dir: The experiment's source directory; the sheet is written into
            its whole-chamber ``data_quality/``.
        overwrite: Replace a sheet even when it already holds a verdict. A sheet
            without any verdict is replaced either way.
    """
    from friendchip.config.store import save_text_atomic

    dq_dir = data_quality_dir(source_dir)
    strips = montage_strips(dq_dir)
    if not strips:
        raise ValueError(f"No montage strips that need a review under {dq_dir}.")
    sheet = dq_dir / REVIEW_SHEET_NAME
    if sheet.exists() and not overwrite:
        try:
            filled = any((r.get("verdict") or "").strip() for r in _read_rows(sheet))
        except (OSError, csv.Error, UnicodeDecodeError):
            filled = True
        if filled:
            raise FileExistsError(
                f"{sheet} already holds verdicts; record it, or pass --overwrite to replace it."
            )
    save_text_atomic(sheet, _to_csv(with_hints(strips)))
    return sheet, len(strips)


def _to_csv(rows: Iterable[Mapping[str, Any]]) -> str:
    import io

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(_SHEET_FIELDS), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k, "") for k in _SHEET_FIELDS})
    return buf.getvalue()


def record_review(
    source_dir: Path,
    *,
    reviewer: str,
    sheet: Path | None = None,
) -> dict[str, Any]:
    """Validate the sheet against the CURRENT strips and write the record.

    Every strip needs one of ``VERDICTS``; a sheet row naming a file that is not
    a current strip is an error too (it was filled in against another draw).
    Raises ``ValueError`` listing every problem; returns the record written.

    Args:
        source_dir: The experiment's source directory; the record goes to its
            whole-chamber ``data_quality/_montage_review.json``.
        reviewer: Who looked, stored in the record; blank is refused.
        sheet: The filled-in sheet; ``None`` reads ``montage_review.csv`` in the
            same ``data_quality/`` directory.
    """
    from friendchip.config.store import save_json_atomic, utc_now_iso

    if not reviewer.strip():
        raise ValueError("A review needs a reviewer name (--reviewer).")
    dq_dir = data_quality_dir(source_dir)
    sheet = Path(sheet) if sheet is not None else dq_dir / REVIEW_SHEET_NAME
    if not sheet.is_file():
        raise ValueError(f"No review sheet at {sheet}; write one with --sheet first.")
    ruled, _any = _ruled_indexes(dq_dir)
    strips = {s["file"]: s for s in montage_strips(dq_dir)}
    if not strips:
        raise ValueError(f"No montage strips that need a review under {dq_dir}.")
    given: dict[str, dict[str, str]] = {}
    seen: set[str] = set()
    problems: list[str] = []
    for row in _read_rows(sheet):
        file = (row.get("file") or "").strip()
        if not file:
            continue
        seen.add(file)
        verdict = (row.get("verdict") or "").strip().lower()
        if file not in strips:
            problems.append(f"{file}: not a strip of the current montage")
        elif verdict not in VERDICTS:
            problems.append(
                f"{file}: verdict {verdict or '(blank)'!r} is not one of {', '.join(VERDICTS)}"
            )
        else:
            given[file] = {"verdict": verdict, "note": (row.get("note") or "").strip()}
    problems += [f"{f}: missing from the sheet" for f in strips if f not in seen]
    if problems:
        raise ValueError(
            f"{len(problems)} problem(s) in {sheet.name}:\n  " + "\n  ".join(problems)
        )
    counts = {v: sum(1 for g in given.values() if g["verdict"] == v) for v in VERDICTS}
    record = {
        "schema": REVIEW_SCHEMA,
        "rule": MONTAGE_REVIEW_RULE,
        "reviewer": reviewer.strip(),
        "reviewed_at": utc_now_iso(),
        "indexes": {rel: _sha256(p) for rel, p in ruled.items()},
        "counts": counts,
        "strips": [
            {
                "file": f,
                **given[f],
                **{
                    k: strips[f][k]
                    for k in ("split", "channel", "pos", "trackID", "segment_index")
                },
            }
            for f in sorted(given)
        ],
    }
    save_json_atomic(dq_dir / REVIEW_RECORD_NAME, record)
    return record
