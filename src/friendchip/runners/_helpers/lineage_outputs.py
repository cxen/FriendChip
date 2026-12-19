"""The one door to a split's lineage outputs: (position, channel, split) -> its files.

A channel's lineage stage leaves, per split, a lineage table (the raw one lineage
writes and the `_updated` one growth_analysis adds its rates to), two label
stacks (`segmentations_strack.h5`, the mask stack the table's ``labelID``
indexes, and `tracking_strack.h5`, relabelled to track ids) and, once the
proximity stage has run, `proximity_strack.csv`. Today each split has a folder
of its own (``Tracking/PosNN/<Channel>/[<split>/]lineage/``) and this module
resolves it; the file names are defined here.

On a channel tracked once over the declared split span (the whole-movie layout) a split's two tables are cut out of the movie's table by
growth_analysis, with rule P (`cut_split_rows`), into the split's own folder
inside the root ``lineage/`` (``lineage/splits/<split>/``); its handle points the
tables there and the stacks and proximity table at the root, and carries the
window the tables were cut to. A cut is bound to the movie table it
was cut from: its record holds that table's fingerprint (size and modification
time), and a cut whose movie table fingerprints otherwise now (lineage re-ran, or
the tree was copied without its timestamps) has no window, so the door hands it to
no reader until growth_analysis cuts it again. Whether its window is still the one
the config declares needs the config, so that half is the driver's
(`stale_cut_reason`, through the runners' stale-cut refusal).

`split_lineage` resolves a (position, channel, split) to a `SplitLineage`;
`channel_lineages` lists every split's for one (position, channel), and
`position_lineages` every channel's for one position;
`lineage_files` wraps a lineage directory a caller already holds. Both give the
same handle, whose paths are meant to be the only spelling of the five files. Which
layout a channel's tree has (per split, or one tree over the whole movie) is
`io.splits.tracked_layout`'s answer, carried on the handle. A
codebase rule (`ASplitsLineageOutputsAreReadThroughTheDoorTests`) lists every site
that still locates one by hand. `lineage_files` carries no split: it serves readers
whose callers hand them a directory today.

Stdlib-only at import, below `scope`, so every other submodule can use it.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from friendchip.io.splits import (
    CHANNEL_SPLIT_EXCLUDES,
    LINEAGE_DIR_NAME,
    PER_SPLIT,
    ROOT_SPLIT_TOKEN,
    TrackedLayout,
    _normalize_token,
    resolve_midap_like_dir,
    tracked_layout,
    tracking_split_dir_name,
)

# scope's logger, by name: scope imports this module, so it cannot import scope.
_logger = logging.getLogger("friendchip.runners")

#: The per-channel lineage table every growth analysis reads.
LINEAGE_CSV_NAME = "track_output_strack_updated.csv"
#: The per-channel table the lineage stage writes, before growth_analysis adds its
#: rates (`LINEAGE_CSV_NAME` is that table plus the rates).
RAW_LINEAGE_CSV_NAME = "track_output_strack.csv"
#: growth_analysis's record of a window fit, beside the fitted table it wrote
#: (`LINEAGE_CSV_NAME`): its input fingerprint is the lineage table's, and
#: `FIT_TABLE_FINGERPRINT_KEY` the fitted table's own. growth_analysis spells the
#: same two names; a test holds them equal.
FIT_RECORD_NAME = "_growth_fit_job.json"
FIT_TABLE_FINGERPRINT_KEY = "table_fingerprint"
#: The mask stack the lineage table's ``labelID`` indexes (lineage writes it
#: beside `TRACK_STACK_H5_NAME`).
MASK_STACK_H5_NAME = "segmentations_strack.h5"
#: The label stack whose ``labels`` are relabelled to track ids, carrying the
#: absolute-frame mapping as its ``frames`` dataset.
TRACK_STACK_H5_NAME = "tracking_strack.h5"
#: Written by the ``proximity`` stage beside each channel's lineage outputs.
PROXIMITY_CSV_NAME = "proximity_strack.csv"
#: Inside a whole-movie ``lineage/``: one folder per split, holding that split's two
#: tables cut out of the movie's.
SPLIT_CUTS_DIR_NAME = "splits"
#: Written last into a split's cut folder: the window its tables were cut to and
#: the rule that cut them. A folder without it holds no complete cut.
SPLIT_CUT_RECORD_NAME = "_split_cut.json"
#: The cut rule's name in that record: rule P, a split's statistics
#: from its own frames only. Bump the suffix when the rule changes what it writes.
#: P2: a division after the window leaves no daughter id on any row (P1 blanked
#: only the division row's).
SPLIT_CUT_RULE = "P2"
#: The cut record's key holding the fingerprint of the movie table it was cut
#: from (`movie_csv`): a cut is current only while that table is unchanged.
SPLIT_CUT_SOURCE_KEY = "source_fingerprint"
#: The advice a stage's stale-cut refusal ends with: growth_analysis is the cut's
#: one writer. A message said without the config ends in `RECUT_ADVICE_NO_CONFIG`.
RECUT_ADVICE = "re-run growth_analysis"
#: What is said in place of `RECUT_ADVICE` of a fitted table left at the root of
#: a channel tracked over the whole movie: with splits declared no stage
#: replaces it, so there is nothing to re-run.
LEFTOVER_FIT_NOTE = (
    "a leftover, harmless, and left on disk: with splits declared, "
    "growth_analysis writes each split's rates under lineage/splits/ and none here"
)
#: Why a declared split of a whole-movie channel has nothing to read while the
#: movie's table is there: growth_analysis, the cut's one writer, has not cut it.
#: The one wording, at the door and in the stage refusal.
NOT_CUT_YET = "not cut yet: run growth_analysis"
#: Why a reader skips a declared split of a whole-movie channel that
#: ``growth_analysis.selected_splits`` leaves out: growth_analysis never cuts it,
#: so there is nothing to read, as on a per-split tree a split it did not fit is
#: skipped (user, 2026-12-01). The one wording, in every reader's
#: warning; a STALE cut of such a split is still refused.
LEFT_UNCUT = "not cut, growth_analysis.selected_splits leaves it out: skipped"
#: The advice for a split declared outside the frames a whole-movie tree was
#: tracked over: no cut can supply frames the movie lacks, so growth_analysis
#: refuses to cut it, and only a re-tracked movie holds them.
RETRACK_ADVICE = "re-run tracking and lineage"
#: What a stale cut of a split ``growth_analysis.selected_splits`` leaves out is
#: told in place of `RECUT_ADVICE` or `RETRACK_ADVICE`: growth_analysis never
#: cuts a split its selection leaves out, so re-running it, or tracking and
#: lineage, leaves the cut stale. ``friendchip cleanup --config`` removes it
#: (`left_out_stale_cuts`), leaving the split uncut, which a reader skips
#: (`LEFT_UNCUT`); selecting it cuts it again. No message tells
#: the user to delete a folder by hand (user, 2026-12-11).
LEFT_OUT_CUT = (
    "growth_analysis.selected_splits leaves it out, so no stage cuts it again"
)

#: `RECUT_ADVICE` of a fitted table of an earlier lineage run, on a tree tracked per
#: split, whose split ``growth_analysis.selected_splits`` leaves out: re-running
#: growth_analysis as it is configured leaves it as it is.
LEFT_OUT_FIT_ADVICE = (
    "growth_analysis.selected_splits leaves it out, so growth_analysis does not fit "
    "it again: select it there and re-run growth_analysis"
)

#: The command `left_out_cut_advice` names: it lists such a cut, and removes it
#: with ``--apply`` (`left_out_stale_cuts`). ``<config>`` stands for
#: the experiment's config, as the re-analyse hint spells it; the backticks keep
#: it from reading as an HTML tag where a reason is rendered as Markdown (the
#: explore notebook's callouts).
LEFT_OUT_CUT_CLEANUP = "`friendchip cleanup --config <config>`"

#: `RECUT_ADVICE` for a message said at this door, which has no config to ask
#: whether ``growth_analysis.selected_splits`` leaves the split out: it names both
#: ways out, so it is true of either split.
RECUT_ADVICE_NO_CONFIG = (
    f"{RECUT_ADVICE}, or, if growth_analysis.selected_splits leaves the split out, "
    f"{LEFT_OUT_CUT_CLEANUP} lists the cut and with --apply removes it"
)


def left_out_cut_advice(*, retrack: bool) -> str:
    """The advice a stale cut of a split growth_analysis leaves out ends with.

    `LEFT_OUT_CUT`, then the two ways out: ``friendchip cleanup --config``
    lists the cut and with ``--apply`` removes it, so a reader skips the split,
    or select it and re-run the stages that make a current cut (tracking and
    lineage first when the split lies outside the tracked span). Never an
    instruction to delete a folder by hand (user, 2026-12-11).

    Args:
        retrack: The split's window lies outside the span the movie was
            tracked over (`window_outside_span`).
    """
    stages = "tracking, lineage and growth_analysis" if retrack else "growth_analysis"
    return (
        f"{LEFT_OUT_CUT}: {LEFT_OUT_CUT_CLEANUP} lists it and with --apply "
        "removes it, so the split is skipped, or select it in "
        f"growth_analysis.selected_splits and re-run {stages}"
    )


#: The fitted tables `SplitLineage.updated_or_raw` has already said it ignores,
#: with the reason: a viewer asks on every request, and one line tells it.
_warned_stale_fits: set[tuple[str, str]] = set()


@dataclass(frozen=True)
class SplitLineage:
    """One (position, channel, split)'s lineage outputs.

    Attributes:
        lineage_dir: The ``lineage/`` directory that holds them today.
        channel: The channel it was resolved for; ``None`` when wrapped from a
            directory.
        split: The split folder's name as found on disk (tracking keeps the typed
            label), ``None`` for the unsplit ``lineage/`` or when wrapped from a
            directory.
        layout: The channel's `TrackedLayout`: on a whole-movie tree the files
            hold every split's rows, ``layout.span`` the frames they cover; `PER_SPLIT` when wrapped from a directory.
        stacks_dir: On a split cut out of a whole-movie table, the root
            ``lineage/`` that holds the two stacks, the proximity table and the
            movie's own table; ``None`` when they sit in ``lineage_dir``.
        window: On such a cut, the ``(first, last)`` frames its tables were cut
            to, from its record (`SPLIT_CUT_RECORD_NAME`); ``None`` before the cut
            is complete, or once the movie table it was cut from has changed. A
            reader that walks the stacks' planes keeps to it (`window_planes`).
        stale: On a cut folder that exists but holds no readable cut, why
            (unfinished, or the movie table is not the one it was cut from);
            ``None`` otherwise.
    """

    lineage_dir: Path
    channel: str | None = None
    split: str | None = None
    layout: TrackedLayout = PER_SPLIT
    stacks_dir: Path | None = None
    window: tuple[int, int] | None = None
    stale: str | None = None

    @property
    def is_cut(self) -> bool:
        """Whether this split's tables are cut out of a whole-movie table."""
        return self.stacks_dir is not None

    @property
    def movie_csv(self) -> Path:
        """The table the lineage stage wrote over the stacks' every frame.

        A cut split's source (the whole movie's table at the root); the split's
        own `raw_csv` otherwise.
        """
        return (self.stacks_dir or self.lineage_dir) / RAW_LINEAGE_CSV_NAME

    @property
    def updated_csv(self) -> Path:
        """The lineage table with growth_analysis's rates (`LINEAGE_CSV_NAME`)."""
        return self.lineage_dir / LINEAGE_CSV_NAME

    @property
    def raw_csv(self) -> Path:
        """The lineage table the lineage stage wrote (`RAW_LINEAGE_CSV_NAME`)."""
        return self.lineage_dir / RAW_LINEAGE_CSV_NAME

    @property
    def masks_h5(self) -> Path:
        """The mask stack the table's ``labelID`` indexes (`MASK_STACK_H5_NAME`)."""
        return (self.stacks_dir or self.lineage_dir) / MASK_STACK_H5_NAME

    @property
    def tracks_h5(self) -> Path:
        """The track-id label stack and its frame mapping (`TRACK_STACK_H5_NAME`)."""
        return (self.stacks_dir or self.lineage_dir) / TRACK_STACK_H5_NAME

    @property
    def proximity_csv(self) -> Path:
        """The proximity stage's per-cell-frame table (`PROXIMITY_CSV_NAME`).

        On a cut split, the movie's table at the root: keyed by the lineage
        stage's ``trackID``, which the cut keeps (``source_trackID`` after the
        jump gate), so a split's rows look themselves up in it.
        """
        return (self.stacks_dir or self.lineage_dir) / PROXIMITY_CSV_NAME

    def _at_whole_movie_root(self) -> bool:
        """Whether the channel is tracked over the whole movie, asked of the folder
        too: a handle wrapped from a directory carries no layout."""
        return (
            self.layout.whole_movie
            or tracked_layout(self.lineage_dir.parent).whole_movie
        )

    def stale_fit_reason(self) -> str | None:
        """Why the fitted table is not a fit of the lineage table beside it, or None.

        Only growth_analysis rewrites the fitted table, so after a re-track and
        lineage it is the earlier tracking's: its ids name other cells of the
        label stack. growth_analysis's own record of the fit decides, by the
        fingerprints it compares before it reuses a fit (name, size and
        modification time, so nothing is read but the record):

        - the lineage table is the recorded one: current;
        - it is not, and the fitted table is: lineage rebuilt it after the fit;
        - neither is: the tree was copied without its timestamps and the record
          says nothing of it, so the fit is kept;
        - no record: the fit may be older than the record is, as on every tree
          fitted before it existed, so it is kept.

        A root tracked over the whole movie is stricter: that layout is younger
        than the record, and growth_analysis writes each split's cut there, not
        the root, so a fit the record does not vouch for is a leftover of the
        unsplit run. A cut is judged by its own record (`stale`), and a fit with
        no lineage table beside it has nothing to be compared with.
        """
        if self.is_cut or not (self.updated_csv.is_file() and self.raw_csv.is_file()):
            return None
        # resume imports scope, which imports us
        from .resume import inputs_fingerprint_matches, read_job_manifest

        whole_movie = self._at_whole_movie_root()
        record = read_job_manifest(self.lineage_dir, FIT_RECORD_NAME)
        if record is None:
            return (
                f"no readable {FIT_RECORD_NAME} beside it, on a channel tracked "
                "over the whole movie since"
            ) if whole_movie else None
        fitted_from = str(record.get("inputs_fingerprint") or "")
        if inputs_fingerprint_matches(fitted_from, [self.raw_csv]):
            return None
        fitted = str(record.get(FIT_TABLE_FINGERPRINT_KEY) or "")
        if not whole_movie and not inputs_fingerprint_matches(
            fitted, [self.updated_csv]
        ):
            return None
        return f"{self.raw_csv.name} is not the table it was fitted from"

    def updated_or_raw(self) -> Path:
        """The table with rates when it is current, else the one lineage wrote.

        A fitted table lineage has since rebuilt the source of
        (`stale_fit_reason`) is ignored, said once per table, never deleted.
        """
        updated = self.updated_csv
        if not updated.exists():
            return self.raw_csv
        reason = self.stale_fit_reason()
        if reason is None:
            return updated
        if (str(updated), reason) not in _warned_stale_fits:
            _warned_stale_fits.add((str(updated), reason))
            _logger.warning(
                "%s: not read, %s; reading %s, which has no growth rates (%s)",
                updated, reason, self.raw_csv.name,
                LEFTOVER_FIT_NOTE if self._at_whole_movie_root()
                else f"{RECUT_ADVICE} for current ones",
            )
        return self.raw_csv


def lineage_files(where: SplitLineage | Path | str) -> SplitLineage:
    """The handle for a lineage directory a caller already holds.

    For a helper whose callers pass a directory today; a `SplitLineage` comes back
    unchanged, so the helper can take either.

    Args:
        where: A channel's (and split's) ``lineage/`` directory, or a handle.
    """
    if isinstance(where, SplitLineage):
        return where
    where = Path(where)
    if (
        where.parent.name == SPLIT_CUTS_DIR_NAME
        and where.parent.parent.name == LINEAGE_DIR_NAME
    ):
        # A split's cut folder inside a whole-movie lineage/.
        root = where.parent.parent
        window, stale = _cut_state(where, root / RAW_LINEAGE_CSV_NAME)
        return SplitLineage(
            where, None, where.name, tracked_layout(root.parent),
            stacks_dir=root, window=window, stale=stale,
        )
    return SplitLineage(where)


def _cut_state(
    cut_dir: Path, movie_csv: Path
) -> tuple[tuple[int, int] | None, str | None]:
    """``(window, why not)`` for a split's cut folder.

    The ``(first, last)`` frames it was cut to, from its record
    (`SPLIT_CUT_RECORD_NAME`, written last); no window when the record is
    absent, unreadable or malformed, names another rule than `SPLIT_CUT_RULE`,
    or holds no fingerprint of ``movie_csv`` or another one than that table's
    now (lineage re-ran, or the tree was copied without its timestamps: the
    fingerprint cannot tell which), so a reader never takes an unfinished, older
    or orphaned cut for this one. ``why not`` is ``None`` with a window, and when
    the folder does not exist (`stale_cut_reason` names a split not cut yet).
    """
    from .resume import fingerprint_inputs  # resume imports scope, which imports us

    if not cut_dir.is_dir():
        return None, None
    try:
        data = json.loads((cut_dir / SPLIT_CUT_RECORD_NAME).read_text("utf-8"))
    except (OSError, ValueError):
        return None, f"no complete cut (no readable {SPLIT_CUT_RECORD_NAME})"
    window = data.get("window") if isinstance(data, dict) else None
    if (
        not isinstance(data, dict)
        or data.get("rule") != SPLIT_CUT_RULE
        or not isinstance(window, list) or len(window) != 2
        or not all(isinstance(v, int) and not isinstance(v, bool) for v in window)
        or window[0] > window[1]
    ):
        return None, (
            f"{SPLIT_CUT_RECORD_NAME} is not a rule {SPLIT_CUT_RULE} record of a window"
        )
    recorded = data.get(SPLIT_CUT_SOURCE_KEY)
    if not isinstance(recorded, str) or not recorded:
        return None, "the cut does not record the movie table it was cut from"
    if recorded != fingerprint_inputs([movie_csv]):
        return None, (
            f"the movie's {movie_csv.name} is not the one this split was cut from "
            "(lineage re-ran, or the tree was copied without timestamps)"
        )
    return (int(window[0]), int(window[1])), None


def split_cut_record(
    window: tuple[int, int], split: str, source_fingerprint: str
) -> dict[str, Any]:
    """The record a split's cut folder gets, last (`SPLIT_CUT_RECORD_NAME`).

    Args:
        window: The ``(first, last)`` frames the tables were cut to.
        split: The split's name as declared.
        source_fingerprint: The movie table's `fingerprint_inputs`, taken before
            it was read for the cut: a table rewritten meanwhile reads stale.
    """
    return {
        "split": split,
        "window": [int(window[0]), int(window[1])],
        "rule": SPLIT_CUT_RULE,
        SPLIT_CUT_SOURCE_KEY: source_fingerprint,
    }


def window_outside_span(
    window: tuple[int, int], span: tuple[int, int] | None
) -> bool:
    """Whether a split's window lies outside a whole-movie tree's tracked span.

    An empty window (first after last), an unrecorded span, or a window
    reaching past either end of the span: the movie lacks frames the split asks
    for, so a cut of it would silently lack them. The rule
    growth_analysis refuses a cut by.

    Args:
        window: The split's declared ``(first, last)`` frames.
        span: The ``(first, last)`` frames the movie was tracked over.
    """
    first, last = window
    return first > last or span is None or first < span[0] or last > span[1]


#: ``growth_scopes.json``'s key naming lineage's own tables the run's
#: ``growth_data.csv`` tables were pooled from, each with its fingerprint, so that
#: a reader of a pooled table refuses it once one is rebuilt.
POOLED_LINEAGE_KEY = "lineage_tables"


def pooled_lineage_record(source_dir: Path, tables: Iterable[Path]) -> dict[str, str]:
    """``{path under source_dir: fingerprint}`` of the lineage tables a run pooled,
    for ``growth_scopes.json``'s `POOLED_LINEAGE_KEY`.

    Args:
        source_dir: The experiment's source directory, the paths' root.
        tables: Lineage's own tables the run read (`SplitLineage.movie_csv`); a
            missing one is left out.
    """
    from .resume import fingerprint_inputs  # resume imports scope, which imports us

    out: dict[str, str] = {}
    for table in sorted({Path(t) for t in tables}):
        if not table.is_file():
            continue
        try:
            key = table.relative_to(source_dir).as_posix()
        except ValueError:
            key = table.as_posix()
        out[key] = fingerprint_inputs([table])
    return out


def pooled_table_refusal(analysis_dir: Path, source_dir: Path) -> str | None:
    """Why a scope's ``growth_data.csv`` may not be read: a lineage table it was
    pooled from was rebuilt since (a re-track, growth_analysis not run again), so
    its rows are another tracking's; ``None`` otherwise.

    Read from the run's ``growth_scopes.json`` (`POOLED_LINEAGE_KEY`). A record
    without that key (a tree analysed before it existed), an unreadable one, and
    a table no longer on disk (a study member or a copy without its
    ``Tracking/`` tree) say nothing: the table is read as before.

    Args:
        analysis_dir: The experiment's ``Growth_rates_analysis/`` directory, where
            the run's record is.
        source_dir: The experiment's source directory, the record's paths' root.
    """
    from friendchip.io.scopes import SCOPE_RECORD_NAME

    from .resume import fingerprint_inputs

    try:
        record = json.loads((analysis_dir / SCOPE_RECORD_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tables = record.get(POOLED_LINEAGE_KEY) if isinstance(record, dict) else None
    if not isinstance(tables, dict):
        return None
    changed = []
    for rel, recorded in sorted(tables.items()):
        path = Path(rel) if Path(rel).is_absolute() else source_dir / rel
        if path.is_file() and fingerprint_inputs([path]) != recorded:
            changed.append(rel)
    if not changed:
        return None
    shown = ", ".join(changed[:3]) + (f" and {len(changed) - 3} more" if len(changed) > 3 else "")
    return (
        f"growth_data.csv is older than {len(changed)} lineage table(s) it was "
        f"pooled from, rebuilt since ({shown}): {RECUT_ADVICE}"
    )


def stale_cut_reason(
    files: SplitLineage,
    declared: tuple[int, int] | None,
    *,
    left_out: bool | None = False,
) -> str | None:
    """Why a cut split's tables may not be read, or ``None``.

    ``None`` for a handle that is no cut. A cut folder not on disk is
    ``None`` while the movie's table is not (lineage has not built the movie, a
    question for lineage's own refusals). A ``declared`` window outside the
    span the movie was tracked over (`window_outside_span`), cut or not, ends in
    `RETRACK_ADVICE`: growth_analysis refuses to cut it, so naming that stage
    would be a dead end. Otherwise a cut folder not on disk is
    `NOT_CUT_YET` (growth_analysis has not cut it), and a cut folder the door's
    reason (`SplitLineage.stale`) or, for a complete cut, a window other than
    ``declared``: the split was moved in the config since it was cut. Each of
    those ends in `RECUT_ADVICE`. A stale cut on disk of a split
    ``growth_analysis.selected_splits`` leaves out (``left_out``) ends instead
    in `left_out_cut_advice`: neither stage would refresh it. With
    ``left_out`` unknown (``None``) it ends in `RECUT_ADVICE_NO_CONFIG`.

    Args:
        files: A handle, resolved with ``unfinished=True`` so a stale cut is
            seen.
        declared: The window the config declares for this split at this
            position now (the runners' declared-window resolver); ``None``
            skips that comparison.
        left_out: ``growth_analysis.selected_splits`` leaves this split out
            (the runners' `split_left_uncut`); ``None`` when the caller has no
            config to ask.
    """
    if not files.is_cut:
        return None
    if not files.lineage_dir.is_dir() and not files.movie_csv.is_file():
        return None
    cut_on_disk = files.lineage_dir.is_dir()
    if declared is not None and window_outside_span(declared, files.layout.span):
        span = files.layout.span
        tracked = f"{span[0]}-{span[1]}" if span else "an unrecorded span"
        advice = (
            left_out_cut_advice(retrack=True) if left_out and cut_on_disk
            else RETRACK_ADVICE
        )
        return (
            f"frames {declared[0]}-{declared[1]} lie outside the frames the movie "
            f"was tracked over ({tracked}); {advice}"
        )
    if not cut_on_disk:
        return NOT_CUT_YET
    if files.window is None:
        reason = files.stale or "no complete cut"
    elif declared is not None and tuple(declared) != files.window:
        reason = (
            f"cut to frames {files.window[0]}-{files.window[1]}, but the split is "
            f"declared over {declared[0]}-{declared[1]} now"
        )
    else:
        return None
    if left_out is None:
        advice = RECUT_ADVICE_NO_CONFIG
    else:
        advice = left_out_cut_advice(retrack=False) if left_out else RECUT_ADVICE
    return f"{reason}; {advice}"


def cut_split_rows(table: Any, window: tuple[int, int]) -> Any:
    """A whole-movie lineage table cut to one split's window, by rule P.

    A split's statistics come from its own frames only: its rows are the frames
    ``a``-``b``; a cell alive before ``a`` is a founder (``trackID_mother``
    blanked, ``first_frame`` = ``a``); a track whose mother has no row in the
    window is a founder; ``last_frame`` is clipped to ``b``; a division none of
    whose daughters has a row in the window is no division (``split`` 0, both
    daughter ids blanked). Every other column, ``trackID`` among them, is kept as
    the lineage stage wrote it: the label stacks and the proximity table are keyed
    by it. Measured against per-split tracking on four positions in three
    splits: tracks, divisions, cycles, lags and selection strength equal to within
    the few links that differ in a split's first frames.

    Args:
        table: The movie's lineage table (`RAW_LINEAGE_CSV_NAME`) as a pandas
            DataFrame, ``globalID`` as a column.
        window: The split's ``(first, last)`` frames, inclusive.
    """
    import numpy as np

    a, b = int(window[0]), int(window[1])
    c = table[(table["frame"] >= a) & (table["frame"] <= b)].copy()
    alive_before = c["first_frame"] < a
    c.loc[alive_before, "first_frame"] = a
    c.loc[alive_before, "trackID_mother"] = np.nan
    c.loc[c["last_frame"] > b, "last_frame"] = b
    return blank_absent_links(c)


def blank_absent_links(table: Any) -> Any:
    """A lineage table whose links name only tracks it still has rows of, in place.

    The ONE rule for a table some rows were taken out of (a split's cut, rows
    outside the chamber): a track whose mother has no row
    is a founder (``trackID_mother`` blanked); a division none of whose
    daughters has a row is no division (``split`` 0, both daughter ids blanked).
    Returns ``table``.

    Args:
        table: A lineage table as a pandas DataFrame with ``trackID``,
            ``trackID_mother``, ``trackID_d1``, ``trackID_d2`` and ``split``.
    """
    import numpy as np

    present = set(table["trackID"].unique())
    orphan = table["trackID_mother"].notna() & ~table["trackID_mother"].isin(present)
    table.loc[orphan, "trackID_mother"] = np.nan
    # The lineage stage names a mother's daughters on EVERY row of it and sets
    # ``split`` on its last row only, which may lie outside the rows kept: the ids
    # are blanked on each row, never only on the division row, or the rows kept
    # name daughters the table has no row of.
    daughters_in = table["trackID_d1"].isin(present) | table["trackID_d2"].isin(present)
    lost = ~daughters_in
    table.loc[lost & (table["split"] == 1), "split"] = 0
    table.loc[lost, ["trackID_d1", "trackID_d2"]] = np.nan
    return table


def window_planes(files: SplitLineage, frames: Sequence[int]) -> list[int]:
    """The stack planes a reader that walks every plane may use for this handle.

    ``frames`` is the stack's absolute frame per plane (its frame index). On a
    split cut out of a whole-movie stack, only the planes inside its window;
    every plane otherwise. A cut with no recorded window is refused: walking the
    whole movie's planes for one split would pool the splits.

    Args:
        files: The handle whose stacks are read.
        frames: The absolute frame of each plane, in plane order.

    Raises:
        ValueError: ``files`` is a cut with no recorded window.
    """
    if not files.is_cut:
        return list(range(len(frames)))
    if files.window is None:
        raise ValueError(
            f"{files.lineage_dir}: this split's cut has no window "
            f"({files.stale or 'no ' + SPLIT_CUT_RECORD_NAME}); "
            f"{RECUT_ADVICE_NO_CONFIG}"
        )
    a, b = files.window
    return [i for i, f in enumerate(frames) if a <= int(f) <= b]


def split_lineage(
    pos_dir: Path,
    channel: str,
    split_token: str,
    *,
    log: logging.Logger | None = None,
    unfinished: bool = False,
) -> SplitLineage | None:
    """The lineage outputs of one (position, channel, split), or ``None``.

    ``None`` when the channel has no directory under ``pos_dir`` (silently) or the
    split resolver finds no lineage directory for the split (it warns). Whether
    each file exists is the caller's question. On a channel tracked over the whole
    movie only `ROOT_SPLIT_TOKEN` resolves, to the whole movie's files; a named
    split resolves to its cut folder inside the root ``lineage/``
    (``lineage/splits/<split>/``, a folder already there matched as above, else
    spelt as tracking names a split's folder), whether or not growth_analysis has
    cut it yet: the tables there, the stacks and the proximity table at the root,
    and the window from the cut's record. A cut with no window (none
    yet, unfinished, or cut from a movie table since rebuilt) is ``None`` to a
    reader, said in `stale_cut_reason`'s words (`NOT_CUT_YET` for one never
    cut), so no reader takes an earlier lineage's rows for the current one;
    ``unfinished`` returns it for its writer and for the driver-side refusal
    that names it.

    Args:
        pos_dir: One position's tracking directory, `Tracking/PosNN/`.
        channel: The channel directory name to look under.
        split_token: The split to resolve (`ROOT_SPLIT_TOKEN` for the unsplit
            ``lineage/``), matched with separators and case ignored, so the
            analyses' sanitised token finds the folder tracking named by the typed
            label.
        log: The logger the split resolver warns through; `None` uses the
            runners' logger.
        unfinished: Also return a cut split's handle when it has no window
            (growth_analysis, which cuts it; a stale-cut refusal).

    Raises:
        ValueError: ``split_token`` is blank. The unsplit run is
            `ROOT_SPLIT_TOKEN`, never ``""``; the resolver would drop a blank
            entry and answer ``None`` without a word.
    """
    if not str(split_token).strip():
        raise ValueError(
            f"blank split token for {channel} under {pos_dir}: the unsplit run is "
            "ROOT_SPLIT_TOKEN"
        )
    ch_dir = Path(pos_dir) / channel
    if not ch_dir.is_dir():
        return None
    layout = tracked_layout(ch_dir)
    if layout.whole_movie and str(split_token).strip() != ROOT_SPLIT_TOKEN:
        cut = _cut_handle(ch_dir / LINEAGE_DIR_NAME, channel, str(split_token), layout)
        if cut.window is None and not unfinished:
            if (reason := stale_cut_reason(cut, None, left_out=None)) is not None:
                # A split never cut is named by the reader's driver first, refused
                # or skipped with the reason that fits (`stale_cut_refusal`). Said
                # again here at warning level, it told a reader skipping a split
                # growth_analysis.selected_splits leaves out to run that stage, so
                # it is said at debug level only.
                (log or _logger).log(
                    logging.DEBUG if reason == NOT_CUT_YET else logging.WARNING,
                    "%s: not read, %s", cut.lineage_dir, reason,
                )
            return None
        return cut
    resolved = resolve_midap_like_dir(
        ch_dir, channel_label=channel, excludes=CHANNEL_SPLIT_EXCLUDES,
        logger=log or _logger, selected_splits=[split_token],
    )
    if resolved is None:
        return None
    return SplitLineage(resolved[0], channel, resolved[1], layout)


def _cut_handle(
    root: Path, channel: str, split_token: str, layout: TrackedLayout
) -> SplitLineage:
    """A split's handle on a whole-movie ``lineage/`` (see `split_lineage`)."""
    cuts = root / SPLIT_CUTS_DIR_NAME
    key = _normalize_token(split_token.strip())
    folder = tracking_split_dir_name(split_token)
    if cuts.is_dir():
        for child in sorted(cuts.iterdir()):
            if child.is_dir() and _normalize_token(child.name) == key:
                folder = child.name
                break
    cut_dir = cuts / folder
    window, stale = _cut_state(cut_dir, root / RAW_LINEAGE_CSV_NAME)
    return SplitLineage(
        cut_dir, channel, folder, layout,
        stacks_dir=root, window=window, stale=stale,
    )


#: Set in an interface scope's split record once its inputs also fingerprint each
#: channel's proximity table, which the interface cell-frame selection reads
#: (`split_input_files` with ``proximity``). A record without it fingerprints
#: the lineage tables alone and is read against them, so a processed experiment
#: does not turn stale on the upgrade. The whole chamber reads no proximity table
#: and never carries it. Both runners that record an interface scope write this
#: one spelling, growth_time_analysis and
#: growth_depth_analysis; only growth_depth_analysis reads it, to decide which
#: inputs an older record is held to. growth_time_analysis resumes on its own
#: split decision and no longer reads it.
PROXIMITY_FINGERPRINTED = "proximity_fingerprinted"


def split_input_files(
    entries: Iterable[tuple[int, Path]],
    channels: Sequence[str],
    split_token: str,
    *,
    masks: bool = False,
    proximity: bool = False,
) -> list[Path]:
    """The lineage files one split reads, for its job record: run and verify alike.

    For each position, then each channel, whose rate table (`updated_csv`)
    exists: that table, then, with ``masks``, the mask stack beside it, then,
    with ``proximity``, the proximity table beside it (absent is fingerprinted as
    absent, so one written later reads stale). A (position,
    channel) without the table reads nothing and adds nothing. The one
    enumerator the analyses that fingerprint their lineage tables share; five runners kept near-copies.

    Args:
        entries: ``(position number, Tracking/PosNN/ directory)`` pairs, in
            order.
        channels: The channel directory names to look under, in order.
        split_token: The split to resolve, as `split_lineage` takes it.
        masks: Also list each table's mask stack (`masks_h5`), which the
            division validation reads.
        proximity: Also list each table's proximity table (`proximity_csv`),
            which an interface scope's cell-frame selection reads.
    """
    paths: list[Path] = []
    for _pos, pos_dir in entries:
        for ch in channels:
            lin = split_lineage(pos_dir, ch, split_token)
            if lin is None or not lin.updated_csv.exists():
                continue
            paths.append(lin.updated_csv)
            if masks:
                paths.append(lin.masks_h5)
            if proximity:
                paths.append(lin.proximity_csv)
    return paths


def channel_lineages(
    pos_dir: Path,
    channel: str,
    *,
    cuts: bool = False,
    unfinished: bool = False,
    declared: Iterable[str] = (),
) -> list[SplitLineage]:
    """Every split's lineage outputs for one (position, channel), as handles.

    The unsplit ``lineage/`` first when there is one, then each split folder's
    ``lineage/`` in name order; a folder in the split door's exclude set
    (`CHANNEL_SPLIT_EXCLUDES`), a hidden one or one without ``lineage/`` is not a
    split. Each handle carries its channel and its split as the folder is named on
    disk (``None`` for the unsplit run). For a reader that walks every split of a
    channel, where `split_lineage` answers one named split.

    All of them, not one: a reader that stitches them must stitch them all
    (taking ``[0]`` renders whichever split sorts first and drops the rest).
    A channel tracked over the whole movie gives its root ``lineage/`` alone: the
    split folders a per-split run left beside it are superseded.
    With ``cuts`` it gives instead each split growth_analysis cut out of it, in
    name order, as `split_lineage` resolves it: a reader of a split's rates
    (a growth movie) reads the cut, never the uncut whole movie. A
    cut folder with no window (unfinished, or cut from a movie table since
    rebuilt) is left out unless ``unfinished``; with ``unfinished``, each of
    ``declared`` that has no cut folder yet is listed too, for a stale-cut
    refusal to name it (`NOT_CUT_YET`).

    Args:
        pos_dir: One position's tracking directory, `Tracking/PosNN/`.
        channel: The channel directory name to look under; a missing one gives
            an empty list, silently.
        cuts: On a whole-movie channel, the split cuts rather than the root.
        unfinished: With ``cuts``, also the cuts with no window, for their
            writer and for a stale-cut refusal (`stale_cut_reason`).
        declared: With ``cuts`` and ``unfinished``, the declared splits' names:
            one with no cut folder is listed as its handle, folder absent.
    """
    channel_dir = Path(pos_dir) / channel
    if not channel_dir.is_dir():
        return []
    results: list[SplitLineage] = []
    direct = channel_dir / LINEAGE_DIR_NAME
    layout = tracked_layout(channel_dir)
    if layout.whole_movie and cuts:
        cut_root = direct / SPLIT_CUTS_DIR_NAME
        handles = [
            _cut_handle(direct, channel, child.name, layout)
            for child in (sorted(cut_root.iterdir()) if cut_root.is_dir() else ())
            if child.is_dir() and not child.name.startswith(".")
        ]
        if unfinished:
            listed = {_normalize_token(h.split or "") for h in handles}
            uncut = [
                _cut_handle(direct, channel, str(name), layout)
                for name in declared
                if str(name).strip()
                and _normalize_token(str(name).strip()) not in listed
            ]
            handles = sorted(
                handles + [h for h in uncut if not h.lineage_dir.is_dir()],
                key=lambda h: h.lineage_dir.name,
            )
        if not unfinished:
            for h in handles:
                if h.window is None:
                    _logger.warning(
                        "%s: not read, %s; %s", h.lineage_dir,
                        h.stale or "no complete cut", RECUT_ADVICE_NO_CONFIG,
                    )
        return [h for h in handles if unfinished or h.window is not None]
    if layout.whole_movie:
        return [SplitLineage(direct, channel, None, layout)]
    if direct.is_dir():
        results.append(SplitLineage(direct, channel, None))
    for child in sorted(channel_dir.iterdir()):
        # The split door's one exclude set, not a second list.
        if (
            child.is_dir() and not child.name.startswith(".")
            and child.name not in CHANNEL_SPLIT_EXCLUDES
        ):
            split_midap = child / LINEAGE_DIR_NAME
            if split_midap.is_dir():
                results.append(SplitLineage(split_midap, channel, child.name))
    return results


def position_lineages(pos_dir: Path, *, cuts: bool = False) -> list[SplitLineage]:
    """Every channel's `channel_lineages` for one position, channel by channel.

    Each channel folder in name order, a hidden one or a file skipped; within a
    channel, `channel_lineages`'s order. A reader that keys on a position's every
    lineage output (a resume record's inputs) reads them here, never by walking
    the position's tree, which also finds a lineage ``--test`` run's
    ``Verifications/lineage/``.

    Args:
        pos_dir: One position's tracking directory, `Tracking/PosNN/`; a missing
            one gives an empty list, silently.
        cuts: As `channel_lineages`: a whole-movie channel's split cuts rather
            than its root.
    """
    pos_dir = Path(pos_dir)
    if not pos_dir.is_dir():
        return []
    return [
        lin
        for ch_dir in sorted(pos_dir.iterdir())
        if ch_dir.is_dir() and not ch_dir.name.startswith(".")
        for lin in channel_lineages(pos_dir, ch_dir.name, cuts=cuts)
    ]


def _discover_midap_dirs(
    tracking_root: Path,
    pos: str,
    channel: str,
) -> list[Path]:
    """Find lineage/ directories for a pos/channel (root + splits).

    The directories of `channel_lineages`, which walks them; kept for callers
    that hold paths.

    Args:
        tracking_root: The experiment's ``Tracking/`` directory.
        pos: The position directory name (``PosNN``).
        channel: The channel directory name.
    """
    return [
        h.lineage_dir for h in channel_lineages(Path(tracking_root) / pos, channel)
    ]
