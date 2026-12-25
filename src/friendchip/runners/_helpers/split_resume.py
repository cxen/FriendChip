"""What the stages that resume split by split share ([INV-21]).

``growth_time_analysis``, ``growth_depth_analysis``, ``single_cell_analysis``,
``interaction_model``, ``lineage_selection`` and ``growth_significance`` keep a split
whose ``_job.json`` says it would come out the same, and redo the others. Here: the record parameters a split's positions,
levels, names, colours and gate RESOLVE to, the decision on one record, the count
``friendchip plan`` shows, and the warnings a record repeats for a kept split.
Each stage keeps its own input files, its other settings and its
``_OUTPUT_DEFINITION``.

The resolved values, never the files they come from: the sample sheet, the config
and ``growth_data.csv`` describe every split, and a change to another split's must
not redo this one. A key or a value that changes here makes every record of the
stages that use it stale, so a test holds them as they are.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from friendchip.io.names import position_name
from friendchip.stages.base import ResumePreview

from .back_wall import anchor_record, chamber_anchor
from .factors import (
    GroupAxis,
    ReplicateGate,
    SparseChannelPairs,
    axis_label,
    axis_slug,
    axis_title_suffix,
    experiment_cell_group,
    left_out_items,
    level_label,
    mixed_channels,
)
from .lineage_outputs import SplitLineage, split_lineage
from .resume import (
    ResumeDecision,
    fingerprint_params,
    job_is_complete,
    read_job_manifest,
)
from .scope import (
    _chamber_depth_um,
    channel_colour,
    channel_legend,
)

#: How many reasons for a redo ``friendchip plan`` shows.
_PREVIEW_REASON_SAMPLE = 3


def split_rate_tables(
    entries: Iterable[tuple[int, Path]], channels: Iterable[str], split_token: str
) -> dict[tuple[int, str], SplitLineage]:
    """One split's fitted lineage tables, by (position number, channel); a pair
    without one is absent.

    Args:
        entries: ``(number, Tracking/PosNN)`` of the positions analysed.
        channels: The channels analysed.
        split_token: The split, or ``ROOT_SPLIT_TOKEN`` for an unsplit run.
    """
    names = list(channels)
    return {
        (number, ch): lin
        for number, pos_dir in entries
        for ch in names
        if (lin := split_lineage(pos_dir, ch, split_token)) is not None
        and lin.updated_csv.exists()
    }


def shown_names(gate: ReplicateGate, numbers: Iterable[int]) -> dict[str, str]:
    """``{PosNN: the name a figure shows}`` for the positions that have one of
    their own (a chamber's).

    Args:
        gate: The stage's gate, which carries the shown names.
        numbers: The positions a figure may name.
    """
    labels = gate.labels or {}
    return {
        position_name(number): str(labels[number])
        for number in sorted(set(numbers))
        if number in labels
    }


def channel_styles(
    palette: Mapping[str, str], groups: Iterable[str]
) -> dict[str, list[str]]:
    """``{group: [colour, name]}``, as the figures draw each channel or cell type.

    Args:
        palette: The experiment's colours (`channel_color_map`).
        groups: The channels and (channel, cell type) groups drawn.
    """
    return {
        group: [channel_colour(palette, group), channel_legend(palette, group)]
        for group in sorted(set(groups))
    }


def split_view_params(
    config: Mapping[str, Any],
    *,
    entries: Sequence[tuple[int, Path]],
    channels: Sequence[str],
    handles: Mapping[tuple[int, str], SplitLineage],
    sparse: SparseChannelPairs,
    gate: ReplicateGate,
    axis: GroupAxis | None,
    levels: Mapping[int, Any],
    identity: Mapping[str, Any] | None,
    palette: Mapping[str, str],
    more_groups: Iterable[str] = (),
    more_named: Iterable[int] = (),
) -> dict[str, Any]:
    """What one split's positions, tables, levels, names, colours, chambers and
    gate resolve to: the part of its record a stage that reads the lineage tables
    per level shares with its siblings.

    Args:
        config: The experiment config, for the chamber's depth and rectangles.
        entries: ``(number, Tracking/PosNN)`` of the positions analysed.
        channels: The channels analysed.
        handles: The tables the split reads (`split_rate_tables`).
        sparse: The gate's verdict on the split (`sparse_channel_pairs`).
        gate: The gate it was judged with.
        axis: The bound grouping axis, or ``None``.
        levels: ``{position number: level}``.
        identity: The experiment's cell identity (`member_cell_identity`).
        palette: The experiment's colours (`channel_color_map`).
        more_groups: Other channels the stage draws (its reporters).
        more_named: Other positions its figures name (reporter exclusions).
    """
    mixed = mixed_channels(identity)
    groups = {
        (number, ch): experiment_cell_group(identity, number, ch, mixed)
        for number, ch in handles
    }
    numbers = [number for number, _ in entries]
    return {
        "channels": list(channels),
        "positions": [position_name(number) for number in numbers],
        # A caption also names the chambers declared out, read or not.
        "shown_as": shown_names(gate, [*numbers, *(gate.excluded or {}), *more_named]),
        "read": {
            f"{position_name(number)}/{ch}": [
                lin.split or "",
                list(lin.window or ()),
                groups[number, ch],
            ]
            for (number, ch), lin in handles.items()
        },
        "styles": channel_styles(palette, [*channels, *groups.values(), *more_groups]),
        "axis": [axis_slug(axis), axis_label(axis), axis_title_suffix(axis)],
        "levels": {
            position_name(number): [
                level_label(level, prefix=axis_title_suffix(axis)),
                str(level),
                isinstance(level, str),
            ]
            for number in numbers
            if (level := levels.get(number)) is not None
        },
        "left_out_of_levels": sorted([int(p), str(ch)] for p, ch in sparse.pairs),
        "left_out_with_partner": sorted(
            [int(p), str(ch)] for p, ch in sparse.coupled_pairs
        ),
        "left_out_reasons": [list(item) for item in left_out_items(sparse, gate)],
        # The crop and stabilisation rectangles and the back-wall buffer, as the
        # depths read them.
        "chamber_depth_um": _chamber_depth_um(config),
        "chambers": {
            position_name(number): anchor_record(chamber_anchor(config, pos_dir.name))
            for number, pos_dir in entries
        },
    }


def split_record_decision(
    output_dir: Path,
    inputs: Sequence[Path],
    params: Mapping[str, Any],
    *,
    force: bool = False,
    unmade_key: str | None = None,
    unmade_phrase: str = "not written last time",
) -> ResumeDecision:
    """Is the record in one split's directory the one a run would write now?

    Settings that cannot be hashed are never a match: their empty fingerprint
    compares with nothing, so every later change would pass unseen.

    Args:
        output_dir: The split's output directory.
        inputs: The files the split reads.
        params: Everything else its outputs depend on, resolved.
        force: ``--force`` and test runs: never a match.
        unmade_key: The record key that lists the outputs that raised. With any listed,
            the split is redone although its inputs match. ``None`` skips this check.
        unmade_phrase: How the reason words that.
    """
    decision = job_is_complete(
        output_dir,
        inputs=list(inputs),
        params=dict(params),
        check_inputs=True,
        owns_dir=False,
        require_params=True,
        force=force,
    )
    if not decision.complete:
        return decision
    if not fingerprint_params(dict(params)):
        return ResumeDecision(False, "settings could not be fingerprinted")
    unmade = (
        (read_job_manifest(output_dir) or {}).get(unmade_key) if unmade_key else None
    )
    if unmade:
        return ResumeDecision(False, f"{unmade_phrase}: {', '.join(unmade)}")
    return decision


def splits_preview(
    stage: str, decisions: Sequence[tuple[str, ResumeDecision]], *, unknown: int = 0
) -> ResumePreview:
    """The count ``friendchip plan`` shows for a stage that resumes by split.

    Args:
        stage: The stage.
        decisions: ``(name, decision)`` of each split: the name a reason gives it
            (`split_log_phrase`) and the stage's own resume decision on it.
        unknown: Splits with nothing on disk to decide from yet.
    """
    skip = sum(decision.complete for _name, decision in decisions)
    return ResumePreview(
        stage,
        skip=skip,
        redo=len(decisions) - skip,
        unknown=unknown,
        reasons=tuple(
            f"{name}: {decision.reason}"
            for name, decision in decisions
            if not decision.complete
        )[:_PREVIEW_REASON_SAMPLE],
    )


@contextmanager
def kept_warnings(log: logging.Logger) -> Generator[list[str]]:
    """Collect the text of every warning ``log`` gives on this thread, for the
    record of the split being analysed: a later run that keeps it repeats them.

    Args:
        log: The stage's logger.
    """
    said: list[str] = []
    thread = threading.get_ident()

    class _Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.thread == thread:
                said.append(record.getMessage())

    handler = _Keep(logging.WARNING)
    log.addHandler(handler)
    try:
        yield said
    finally:
        log.removeHandler(handler)
