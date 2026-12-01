"""Depth x time binning: a value's median per (frame, depth bin), and its group median.

Depth is the distance from the chamber's one exit, and a value can vary along it
and, after a medium switch, over time. A depth x time map shows both at once. The binning lives
here, not in a runner, because two stages read it: ``growth_depth_analysis`` draws
the maps, and ``data_quality``'s steady-state detector judges
steadiness on the same depth profile rather than on a chamber-wide mean, which
hides a deep zone reorganising while the mouth holds still.

Bins are anchored at depth 0 like the depth profiles (bin b covers [b*w, (b+1)*w),
a depth on an edge goes to the bin above), so a bin is the same slice of the
chamber in every position and can be pooled. Depth itself comes from the caller,
through the one depth door (``scope._opening_depth_um``).

A bin is drawn only where it rests on data: a position's bin needs
``MIN_CELLS_PER_BIN`` measured cell-frames, and a group's median needs at least
two positions (or the group's only one). The counts are kept in the tables.

The edges summarise a panel per frame by where it changes: the depth
where growth falls to half its mouth-band rate (`growth_edge_depth`), the depth of
a reporter's maximum (`reporter_peak_depth`), and, per split, their median over
the frames a steady-state record calls steady (`steady_state_depth`).

A reporter's brightness is what a cell holds; `promoter_activity` turns it into
what the cell makes, dc/dt + λc along each track, a per-cell-frame
value the maps bin like any other. Its along-track derivative is
`along_track_rate`, which ``single_cell_analysis`` also reads.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import numpy as np

from friendchip.io.names import position_name

from .scope import REPORTER_BACKGROUNDS, expression_value_column

#: Fewest measured cell-frames for one position's (frame, depth bin) median to be
#: shown. Below it the bin is mostly one or two cells, and the mouth row of a
#: chamber (cells leaving) turns to confetti.
MIN_CELLS_PER_BIN = 3

#: Fewest positions with a median in a (frame, depth bin) for a group's median
#: there (or all of the group's positions, when it has fewer).
MIN_POSITIONS_PER_GROUP_BIN = 2

#: The note every reporter map carries: a reading in a cell also holds the other
#: fluorophore's leak, and no background is established as right. Each map
#: shows ONE background; its twins with the others are separate figures.
BLEED_THROUGH_NOTE = (
    "no bleed-through correction; the gap, the outside and the local background "
    "are drawn in separate figures, none is established as right"
)


#: Where cells stop growing they stop diluting their fluorescent protein, so a
#: reporter map there shows protein made earlier, not what is made now.
STORED_SIGNAL_NOTE = (
    "brightness is protein the cells hold: where they stopped growing it "
    "records the past, not current expression"
)

#: The growth value's name in the depth x time table and figures.
MAP_GROWTH = "growth"

#: The speed toward the exit's value name in a depth bin table: `depth_time_bins`
#: names its columns ``exit_speed_median`` and ``exit_speed_n``.
MAP_EXIT_SPEED = "exit_speed"

#: The values measured from the masks and tracks alone, never a reporter reading:
#: a reporter-only exclusion (``reporter_excluded``) leaves a position's
#: reporter values out of a group median, never these.
#: Every other value is a reporter's (`map_reporter_values`, `map_activity_values`).
NOT_REPORTER_VALUES = frozenset({MAP_GROWTH, MAP_EXIT_SPEED})

#: The growth column `promoter_activity` reads by default: the per-window rate
#: (ln units, per hour) the maps draw.
GROWTH_RATE_COLUMN = "growth_rate_sliding_window"

#: What a promoter-activity map shows, written on each.
ACTIVITY_NOTE = (
    "activity = dc/dt + growth rate x c along each cell's track (c = the cell's "
    "mean minus the background), counts per hour, a derivative of a noisy reading, "
    "with no maturation delay modelled"
)

#: The reporter-onset caveat every promoter-activity map carries: the two
#: fluorescent proteins mature at different speeds, and how much depends on the
#: green variant, which a construct may not record (values read from Balleza et
#: al. 2018, Table 1).
MATURATION_NOTE = (
    "Reporter onsets are not directly comparable: red proteins mature slower "
    "than green ones, by a factor that depends on the green variant (maturation "
    "t50 in E. coli at 37 C: mCherry-L about 37 min, sfGFP about 14 min, 2.7x, "
    "GFPmut3 about 4 min, 9x; Balleza et al. 2018, Nat Methods 15:47), so red "
    "onsets lag green ones by tens of minutes even for simultaneous induction, "
    "and the matured fraction of each protein also depends on the growth rate."
)


def map_reporter_value(reporter: str, background: str) -> str:
    """One reporter's depth x time value name against one background.

    ``<reporter>_minus_<background>``, e.g. ``GFP_minus_local``.

    Args:
        reporter: The reporter channel's name, as in the lineage table.
        background: One of `REPORTER_BACKGROUNDS`.
    """
    return f"{reporter}_{expression_value_column(background).removeprefix('expression_')}"


def map_reporter_values(reporter: str) -> tuple[str, ...]:
    """One reporter's depth x time value names, one per `REPORTER_BACKGROUNDS` entry.

    In that order (`map_reporter_value` names each).

    Args:
        reporter: The reporter channel's name, as in the lineage table.
    """
    return tuple(map_reporter_value(reporter, bg) for bg in REPORTER_BACKGROUNDS)


def map_activity_value(reporter: str, background: str) -> str:
    """One reporter's promoter-activity value name against one background.

    ``activity_`` before `map_reporter_value`, so the activity of the reporter
    minus the gap background is ``activity_<reporter>_minus_gap``.

    Args:
        reporter: The reporter channel's name, as in the lineage table.
        background: One of `REPORTER_BACKGROUNDS`.
    """
    return f"activity_{map_reporter_value(reporter, background)}"


def map_activity_values(reporter: str) -> tuple[str, ...]:
    """One reporter's promoter-activity value names, one per `REPORTER_BACKGROUNDS`
    entry, in that order (`map_activity_value` names each).

    Args:
        reporter: The reporter channel's name, as in the lineage table.
    """
    return tuple(map_activity_value(reporter, bg) for bg in REPORTER_BACKGROUNDS)


def depth_bin_centre(depth_um: Any, bin_um: float) -> Any:
    """The centre (µm) of the anchored bin each depth falls in.

    Args:
        depth_um: Depths in µm from the opening (array-like); NaN stays NaN.
        bin_um: The bin width in µm, positive.
    """
    depth = np.asarray(depth_um, dtype=float)
    return (np.floor(depth / float(bin_um)) + 0.5) * float(bin_um)


def depth_time_bins(
    depth_um: Any,
    frames: Any,
    values: Mapping[str, Any],
    *,
    bin_um: float,
) -> Any:
    """Per (frame, depth bin): each value's median and how many cell-frames gave it.

    Returns a pandas DataFrame with ``frame``, ``depth_bin_center_um`` and, for each
    name in ``values``, ``<name>_median`` and ``<name>_n`` (finite values in the
    bin). A bin with fewer than `MIN_CELLS_PER_BIN` finite values has a NaN median
    and keeps its count. Rows without a finite depth or frame are left out.

    Args:
        depth_um: One cell-frame per entry: its depth in µm from the opening.
        frames: The absolute frame number of each entry.
        values: ``{name: per-entry values}``, each as long as ``depth_um``; NaN is
            "not measured" and is not counted.
        bin_um: The depth bin width in µm, positive.
    """
    import pandas as pd

    depth = np.asarray(depth_um, dtype=float)
    frame = np.asarray(frames, dtype=float)
    keep = np.isfinite(depth) & np.isfinite(frame)
    table = pd.DataFrame({
        "frame": frame[keep].astype(int),
        "depth_bin_center_um": depth_bin_centre(depth[keep], bin_um),
    })
    for name, column in values.items():
        table[name] = np.asarray(column, dtype=float)[keep]
    if table.empty:
        return pd.DataFrame(
            columns=["frame", "depth_bin_center_um"]
            + [f"{n}_{s}" for n in values for s in ("median", "n")]
        )
    grouped = table.groupby(["frame", "depth_bin_center_um"], sort=True)
    out = grouped.size().reset_index()[["frame", "depth_bin_center_um"]]
    for name in values:
        stats = grouped[name].agg(["median", "count"]).reset_index(drop=True)
        n = stats["count"].astype(int).to_numpy()
        median = stats["median"].to_numpy(dtype=float, copy=True)
        median[n < MIN_CELLS_PER_BIN] = np.nan
        out[f"{name}_median"] = median
        out[f"{name}_n"] = n
    return out


def _left_out_for(rows: Any, value: str) -> Any:
    """Per row: does a group median of *value* leave it out? The replicate gate's
    ``left_out`` for every value; ``reporter_excluded`` for a reporter
    value only, so a reporter-only exclusion never touches the growth rate or the
    speed toward the exit (`NOT_REPORTER_VALUES`)."""
    out = np.zeros(len(rows), dtype=bool)
    if "left_out" in rows.columns:
        out |= rows["left_out"].fillna(False).astype(bool).to_numpy()
    from .factors import REPORTER_FLAG_COLUMN

    if value not in NOT_REPORTER_VALUES and REPORTER_FLAG_COLUMN in rows.columns:
        out |= rows[REPORTER_FLAG_COLUMN].fillna(False).astype(bool).to_numpy()
    return out


def group_depth_time_median(
    table: Any,
    value: str,
    groups: Mapping[int, Any],
    *,
    channel: str | None = None,
) -> Any:
    """Per (group, frame, depth bin): the median over the group's positions.

    ``table`` is the per-position map (`depth_time_bins` rows tagged with
    ``position`` and ``channel``); ``value`` names a ``<value>_median`` column.
    Each position counts once, whatever its cell count, so one crowded chamber
    does not outvote the others. A group bin needs two positions with a median
    there, or the group's only position when it has one. Returns a DataFrame with
    ``group``, ``frame``, ``depth_bin_center_um``, ``value`` and ``n_positions``.

    Args:
        table: The per-position depth x time table (a pandas DataFrame).
        value: The value's name; ``<value>_median`` is read.
        groups: ``{position number: group}``; a position not in it is not drawn.
        channel: Only this channel's rows, when given.

    A row whose ``left_out`` column is true (the replicate gate took its
    position x channel out of level statistics in that split: sparse, coupled or
    declared, ``factors.sparse_row_mask``) is not counted; it stays in ``table``.
    Nor, for a reporter value (any not in `NOT_REPORTER_VALUES`), is a row whose
    ``reporter_excluded`` column is true (``acquisition.reporter_excluded_positions``): its
    position's reporter readout is declared out, its growth is not.
    """
    import pandas as pd

    col = f"{value}_median"
    rows = table
    if channel is not None:
        rows = rows[rows["channel"] == channel]
    rows = rows[~_left_out_for(rows, value)]
    rows = rows[rows["position"].astype(int).isin(list(groups))]
    rows = rows.assign(group=rows["position"].astype(int).map(groups))
    empty = pd.DataFrame(
        columns=["group", "frame", "depth_bin_center_um", "value", "n_positions"]
    )
    if rows.empty or col not in rows.columns:
        return empty
    size = rows.groupby("group")["position"].nunique()
    measured = rows.dropna(subset=[col])
    if measured.empty:
        return empty
    stats = (
        measured.groupby(["group", "frame", "depth_bin_center_um"])[col]
        .agg(value="median", n_positions="count")
        .reset_index()
    )
    need = stats["group"].map(
        lambda g: min(MIN_POSITIONS_PER_GROUP_BIN, int(size.get(g, 1)))
    )
    stats.loc[stats["n_positions"] < need, "value"] = np.nan
    return stats


def depth_time_panels(
    table: Any,
    value: str,
    groups: Mapping[int, Any],
    *,
    pooled: bool,
    channel: str,
    axis: Any,
    labels: Mapping[int, str] | None = None,
) -> list[tuple[str, str, Any]]:
    """``[(key, title, rows)]``: the panels of one (channel, value) depth x time view.

    The ONE place a panel is defined, so the maps (``growth_depth_analysis``) and
    the steady-state detector (``data_quality``) judge and draw the same thing.
    Grouped: one panel per level of the grouping factor (in sorted order), its
    rows the group median (`group_depth_time_median`), keyed by the level's
    label (`level_text`: ``Cm 12`` only on the Cm axis) and titled with how many
    positions it rests on. Pooled: one panel per position in number order, keyed
    and titled ``PosNN``. ``rows`` hold ``frame``, ``depth_bin_center_um`` and
    ``value``.

    Args:
        table: The per-position depth x time table (`depth_time_bins` rows with
            ``position``, ``channel`` and, optionally, ``left_out`` and
            ``reporter_excluded``, which a group median honours as
            `group_depth_time_median` does).
        value: The value's name; ``<value>_median`` is read.
        groups: ``{position number: level}``.
        pooled: The experiment is not grouped: a panel per position.
        channel: The channel (or cell group) the view is of.
        axis: The bound grouping axis (a `GroupAxis`, or ``None`` when unbound),
            which names a grouped panel's level. Its key is also where
            data_quality records the panel's steady intervals, so every reader
            passes the same axis.
        labels: ``{chamber number: shown name}`` (`chamber_labels`): a pooled
            panel's TITLE names a chamber ``PosNN-kk``; its key stays ``PosNN``,
            which data_quality's record is keyed by. `None` titles it ``PosNN``.
    """
    import pandas as pd

    from .factors import level_text

    col = f"{value}_median"
    rows = table[table["channel"] == channel]
    if col not in rows.columns:
        return []
    if pooled:
        return [
            (position_name(int(p)), (labels or {}).get(int(p)) or position_name(int(p)),
             rows[rows["position"] == p][["frame", "depth_bin_center_um", col]]
             .rename(columns={col: "value"}))
            for p in sorted(pd.unique(rows["position"]), key=int)
        ]
    medians = group_depth_time_median(rows, value, dict(groups), channel=channel)
    counts = panel_position_counts(rows, value, groups, channel=channel, axis=axis)
    panels: list[tuple[str, str, Any]] = []
    for level in sorted(pd.unique(medians["group"].dropna())):
        label = level_text(level, axis)
        panels.append((label, f"{label}  (median of {counts.get(label, 0)})",
                       medians[medians["group"] == level]))
    return panels


def panel_position_counts(
    table: Any, value: str, groups: Mapping[int, Any], *, channel: str, axis: Any
) -> dict[str, int]:
    """``{level label: positions}``: how many positions a grouped panel of *value*
    is the median of, after the gate and, for a reporter value, the reporter-only
    exclusions (`_left_out_for`). The one count a panel title states, so a figure
    drawing two values (the edges figure: a growth edge and reporter peaks) can
    say both when they differ.

    Args:
        table: The per-position depth x time table (as `depth_time_panels` reads).
        value: The value's name; a growth panel and a reporter panel can differ.
        groups: ``{position number: level}``.
        channel: The channel (or cell group) the view is of.
        axis: The bound grouping axis, or ``None``: the key is the level's
            `level_text`, as `depth_time_panels` keys a panel.
    """
    from .factors import level_text

    rows = table[table["channel"] == channel]
    kept = rows[~_left_out_for(rows, value)]
    level = kept["position"].astype(int).map(groups)
    counts = kept.assign(level=level).dropna(subset=["level"]).groupby(
        "level")["position"].nunique()
    return {level_text(lv, axis): int(n) for lv, n in counts.items()}


# ---------------------------------------------------------------------------
# Edge depths: where a depth x time panel changes
# ---------------------------------------------------------------------------

#: The growth edge is where the growth rate falls to this fraction of the
#: mouth-band rate.
EDGE_HALF_FRACTION = 0.5

#: How deep (µm) the mouth band reaches past the shallowest populated bin of a
#: frame. The crop leaves the true mouth out, so the band starts at the first
#: bin that holds cells, not at depth 0. Four default 2 µm bins, so the
#: reference rests on several bins rather than the noisy mouth row alone, and
#: still two bins at any bin width up to 7 µm; a sixth of the depth a 60 µm
#: chamber's crop typically images, so the reference stays near the opening.
MOUTH_BAND_UM = 8.0

#: Fewest populated bins in the mouth band for a growth edge to be measured.
MOUTH_MIN_BINS = 2

#: ``edge_status`` values: an edge found; growth never falls to half within the
#: measured depth (depth NaN, never the chamber length); too few populated bins
#: in the mouth band; a mouth-band rate at or below zero (half of it means
#: nothing); no populated bin in the frame at all.
EDGE_FOUND = "edge"
EDGE_CENSORED = "censored_beyond_chamber"
EDGE_NO_MOUTH = "no_mouth_band"
EDGE_NO_GROWTH = "no_growth_at_mouth"
EDGE_NO_DATA = "no_data"

#: ``peak_status`` values: a peak inside the measured depth; the maximum is in
#: the deepest populated bin, so the true peak may lie deeper; no populated bin.
PEAK_FOUND = "peak"
PEAK_AT_DEEPEST = "at_deepest_bin"
PEAK_NO_DATA = "no_data"

#: ``steady_status`` values of a split's steady-state depth: a median over the
#: recorded steady frames; censored (at least half of those frames are); the
#: record has no steady interval in the split; it has steady frames but none
#: with a value; no record for this panel (data_quality not run).
STEADY_FOUND = "steady"
STEADY_CENSORED = EDGE_CENSORED
STEADY_NONE = "no_steady_interval"
STEADY_NO_VALUE = "no_value"
STEADY_NOT_ASSESSED = "not assessed"


def _populated_profiles(rows: Any) -> Any:
    """``{frame: (depths, values)}``: each frame's finite bins in depth order."""
    frame = np.asarray(rows["frame"], dtype=float)
    depth = np.asarray(rows["depth_bin_center_um"], dtype=float)
    value = np.asarray(rows["value"], dtype=float)
    out: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    keep = np.isfinite(frame)
    for f in sorted({int(x) for x in frame[keep]}):
        sel = (frame == f) & np.isfinite(depth) & np.isfinite(value)
        order = np.argsort(depth[sel], kind="stable")
        out[f] = (depth[sel][order], value[sel][order])
    return out


def growth_edge_depth(rows: Any) -> Any:
    """Per frame: the depth where growth falls to half the mouth-band rate.

    Read on one panel's rows (one position, or a group median): the populated
    bins of each frame in depth order. The *mouth band* is the populated bins
    whose centre lies within `MOUTH_BAND_UM` of the shallowest populated one, and
    its rate the median of their values. The edge is the first populated bin at
    or below `EDGE_HALF_FRACTION` of that rate whose next populated bin is too
    (or which is the deepest), so a single noisy bin never makes an edge; its
    depth is interpolated linearly between that bin's centre and the populated
    bin before it, or is the bin's centre when none is before it. A frame whose
    growth never falls that far is `EDGE_CENSORED` with a NaN depth: deeper
    than measured, which the deepest populated depth beside it bounds.

    Returns a pandas DataFrame, one row per frame: ``frame``, ``edge_depth_um``,
    ``edge_status`` (`EDGE_FOUND`, `EDGE_CENSORED`, `EDGE_NO_MOUTH`,
    `EDGE_NO_GROWTH`, `EDGE_NO_DATA`), ``mouth_band_rate``,
    ``mouth_band_start_um`` and ``mouth_band_end_um`` (the band's first and last
    bin centres), ``n_mouth_bins`` and ``deepest_bin_um``.

    Args:
        rows: One depth x time panel (a pandas DataFrame with ``frame``,
            ``depth_bin_center_um`` and ``value``, as `depth_time_panels` gives);
            NaN values are unpopulated bins.
    """
    import pandas as pd

    nan = float("nan")
    records = []
    for frame, (depth, value) in _populated_profiles(rows).items():
        rec: dict[str, Any] = {
            "frame": frame, "edge_depth_um": nan, "edge_status": EDGE_NO_DATA,
            "mouth_band_rate": nan, "mouth_band_start_um": nan,
            "mouth_band_end_um": nan, "n_mouth_bins": 0, "deepest_bin_um": nan,
        }
        records.append(rec)
        if depth.size == 0:
            continue
        band = depth < depth[0] + MOUTH_BAND_UM
        rec.update(
            mouth_band_start_um=float(depth[0]),
            mouth_band_end_um=float(depth[band][-1]),
            n_mouth_bins=int(band.sum()),
            deepest_bin_um=float(depth[-1]),
        )
        if band.sum() < MOUTH_MIN_BINS:
            rec["edge_status"] = EDGE_NO_MOUTH
            continue
        mouth = float(np.median(value[band]))
        rec["mouth_band_rate"] = mouth
        if mouth <= 0:
            rec["edge_status"] = EDGE_NO_GROWTH
            continue
        threshold = EDGE_HALF_FRACTION * mouth
        below = value <= threshold
        rec["edge_status"] = EDGE_CENSORED
        for i in np.flatnonzero(below):
            if i + 1 < below.size and not below[i + 1]:
                continue  # one bin alone: not yet an edge
            if i == 0:
                edge = float(depth[0])
            else:
                d0, d1 = float(depth[i - 1]), float(depth[i])
                v0, v1 = float(value[i - 1]), float(value[i])
                edge = d1 if v0 == v1 else d0 + (v0 - threshold) * (d1 - d0) / (v0 - v1)
            rec.update(edge_depth_um=edge, edge_status=EDGE_FOUND)
            break
    return pd.DataFrame(records, columns=[
        "frame", "edge_depth_um", "edge_status", "mouth_band_rate",
        "mouth_band_start_um", "mouth_band_end_um", "n_mouth_bins", "deepest_bin_um",
    ])


def reporter_peak_depth(rows: Any) -> Any:
    """Per frame: the depth bin of a reporter's maximum.

    Read on one panel's rows (one position, or a group median) of one reporter
    value (the reporter minus ONE background; call it once per background). The
    peak is the centre of the populated bin holding the largest value; on a tie,
    the shallowest. A maximum in the deepest populated bin is `PEAK_AT_DEEPEST`:
    the profile may still rise beyond it.

    Returns a pandas DataFrame, one row per frame: ``frame``, ``peak_depth_um``,
    ``peak_value``, ``peak_status`` (`PEAK_FOUND`, `PEAK_AT_DEEPEST`,
    `PEAK_NO_DATA`) and ``n_bins`` (the populated bins compared).

    Args:
        rows: One depth x time panel (a pandas DataFrame with ``frame``,
            ``depth_bin_center_um`` and ``value``, as `depth_time_panels` gives);
            NaN values are unpopulated bins.
    """
    import pandas as pd

    nan = float("nan")
    records = []
    for frame, (depth, value) in _populated_profiles(rows).items():
        if depth.size == 0:
            records.append({"frame": frame, "peak_depth_um": nan, "peak_value": nan,
                            "peak_status": PEAK_NO_DATA, "n_bins": 0})
            continue
        i = int(np.argmax(value))  # the first maximum: the shallowest on a tie
        records.append({
            "frame": frame, "peak_depth_um": float(depth[i]),
            "peak_value": float(value[i]),
            "peak_status": PEAK_AT_DEEPEST if i == depth.size - 1 and depth.size > 1
            else PEAK_FOUND,
            "n_bins": int(depth.size),
        })
    return pd.DataFrame(records, columns=[
        "frame", "peak_depth_um", "peak_value", "peak_status", "n_bins",
    ])


def steady_state_depth(
    per_frame: Any,
    intervals: Any,
    first_frame: int,
    last_frame: int,
    *,
    depth_column: str,
    status_column: str,
) -> dict[str, Any]:
    """One split's steady-state depth: the median over its recorded steady frames.

    The steady frames are those of the ``steady`` intervals in *intervals* (the
    panel's steady-state record, data_quality's) that fall in
    [*first_frame*, *last_frame*]; nothing here judges steadiness. A censored
    frame (`EDGE_CENSORED`) counts as deeper than any measured depth, never as
    missing, so at least half of the steady frames censored makes the split's
    depth censored too; a frame with no value of either kind is not counted.

    Returns ``{"steady_status", "steady_depth_um", "n_steady_frames",
    "n_steady_intervals", "n_censored", "steady_first_frame",
    "steady_last_frame"}`` (the frames counted, and the first and last steady
    frame in the split); ``steady_status`` is `STEADY_FOUND`,
    `STEADY_CENSORED`, `STEADY_NONE`, `STEADY_NO_VALUE` or `STEADY_NOT_ASSESSED`
    (``intervals`` is None), the depth NaN unless found.

    Args:
        per_frame: Per-frame depths (a pandas DataFrame with ``frame``,
            *depth_column* and *status_column*, as `growth_edge_depth` or
            `reporter_peak_depth` give).
        intervals: The panel's recorded intervals (``[{start_frame, end_frame,
            kind, ...}]``), or None when there is no record.
        first_frame: The split's first frame.
        last_frame: The split's last frame.
        depth_column: The depth column of *per_frame*.
        status_column: The status column of *per_frame*.
    """
    nan = float("nan")
    out: dict[str, Any] = {
        "steady_status": STEADY_NOT_ASSESSED, "steady_depth_um": nan,
        "n_steady_frames": 0, "n_steady_intervals": 0, "n_censored": 0,
        "steady_first_frame": None, "steady_last_frame": None,
    }
    if intervals is None:
        return out
    frames: set[int] = set()
    n_intervals = 0
    for item in intervals:
        if item.get("kind") != "steady":
            continue
        lo = max(int(item["start_frame"]), int(first_frame))
        hi = min(int(item["end_frame"]), int(last_frame))
        if lo <= hi:
            frames.update(range(lo, hi + 1))
            n_intervals += 1
    out["n_steady_intervals"] = n_intervals
    if not frames:
        out["steady_status"] = STEADY_NONE
        return out
    out.update(steady_first_frame=min(frames), steady_last_frame=max(frames))
    rows = per_frame[per_frame["frame"].astype(int).isin(frames)]
    depth = np.asarray(rows[depth_column], dtype=float)
    censored = (rows[status_column] == EDGE_CENSORED).to_numpy()
    depth = np.where(censored, np.inf, depth)
    depth = depth[np.isfinite(depth) | censored]
    out["n_steady_frames"] = int(depth.size)
    out["n_censored"] = int(censored.sum())
    if depth.size == 0:
        out["steady_status"] = STEADY_NO_VALUE
        return out
    median = float(np.median(depth))
    if not np.isfinite(median):
        out["steady_status"] = STEADY_CENSORED
        return out
    out.update(steady_status=STEADY_FOUND, steady_depth_um=median)
    return out


# ---------------------------------------------------------------------------
# Promoter activity: what a cell makes, not what it holds
# ---------------------------------------------------------------------------


def promoter_activity(
    df: Any,
    channel: str,
    *,
    hours: Any,
    growth_column: str = GROWTH_RATE_COLUMN,
) -> Any:
    """Per cell-frame: dc/dt + λc, one reporter's promoter activity per unit volume.

    A cell's mean brightness ``c`` is a concentration: growth dilutes it at the
    growth rate λ, so ``dc/dt = p − λc`` for a production rate ``p`` per unit
    volume, and ``p = dc/dt + λc``. ``c`` is the reporter's mean minus each
    background (`expression_columns`, each side by side); λ is the row's own
    per-window growth rate (``growth_column``, ln units per hour). No
    bleed-through correction, and no maturation delay, is applied.

    dc/dt is taken along each track (`along_track_rate`): rows sharing a ``trackID`` (and a
    ``segment_index`` when the table has one, so a jump-gate segment is never
    differenced into the next) in frame order, split into runs wherever the
    frame number steps by anything but one. A division starts a new ``trackID``,
    so it is never differenced across. Inside a run the difference is centred,
    ``(c[i+1] − c[i−1]) / (t[i+1] − t[i−1])`` on the rows' own times; at a run's
    first or last row it is one-sided (forward, backward). A row is NaN when its
    run has one row, when its ``c``, its λ or a time is NaN, when a neighbour the
    difference uses has a NaN ``c``, or when ``segment_index`` is negative (a
    jump-gate fragment too short to fit, which keeps its source id). A
    sliding-window rate is blank near each end of a track, so activity is too.

    Returns a pandas DataFrame indexed like *df* (its row order kept) with the
    columns `map_activity_values` names, one per `REPORTER_BACKGROUNDS` entry
    (``activity_<channel>_minus_gap``, ...), in counts per hour.

    Args:
        df: A lineage per-cell table (a pandas DataFrame) with ``trackID``,
            ``frame``, the growth column and the reporter's columns
            (`reporter_columns`); ``segment_index`` is used when present. Not
            modified. A missing column raises `KeyError`.
        channel: The reporter channel's name.
        hours: Each row's acquisition time in hours (array-like, as long as
            *df*); differences of it are the time steps, so its origin does not
            matter.
        growth_column: The growth-rate column, in ln units per hour.
    """
    import pandas as pd

    from .scope import expression_columns

    names = map_activity_values(channel)
    if len(df) == 0:
        return pd.DataFrame({name: pd.Series(dtype=float) for name in names},
                            index=df.index)
    rate = pd.to_numeric(df[growth_column], errors="coerce").to_numpy(dtype=float)
    every = expression_columns(df, channel)
    out = pd.DataFrame(index=df.index)
    for bg in REPORTER_BACKGROUNDS:
        c = every[expression_value_column(bg)].to_numpy(dtype=float)
        out[map_activity_value(channel, bg)] = (
            along_track_rate(df, c, hours=hours) + rate * c)
    return out


def along_track_rate(df: Any, values: Any, *, hours: Any) -> Any:
    """Per row: d(value)/dt along the row's own track, on the rows' own times.

    The one along-track differencer: `promoter_activity` takes dc/dt from it,
    and ``single_cell_analysis`` the rate of change of each cell's total
    fluorescence. Rows sharing a ``trackID`` (and a
    ``segment_index`` when the table has one, so a jump-gate segment is never
    differenced into the next) are taken in frame order and split into runs
    wherever the frame number steps by anything but one. A division starts a new
    ``trackID``, so it is never differenced across. Inside a run the difference
    is centred, ``(v[i+1] − v[i−1]) / (t[i+1] − t[i−1])``; at a run's first or
    last row it is one-sided (forward, backward). A row is NaN when its run has
    one row, when a value or time the difference uses is NaN, when the time step
    is not positive, or when ``segment_index`` is negative (a jump-gate fragment
    too short to fit, which keeps its source id).

    Returns a float numpy array as long as *df*, in *df*'s row order.

    Args:
        df: A lineage per-cell table (a pandas DataFrame) with ``trackID`` and
            ``frame``; ``segment_index`` is used when present. Not modified.
        values: The value per row (array-like, as long as *df*).
        hours: Each row's acquisition time in hours (array-like, as long as
            *df*); differences of it are the time steps, so its origin does not
            matter.
    """
    import pandas as pd

    n = len(df)
    value = np.asarray(values, dtype=float).reshape(-1)
    time = np.asarray(hours, dtype=float).reshape(-1)
    for what, given in (("hours", time), ("values", value)):
        if given.size != n:
            raise ValueError(f"{what} has {given.size} values for {n} rows")
    if n == 0:
        return np.empty(0, dtype=float)
    track = pd.to_numeric(df["trackID"], errors="coerce").to_numpy(dtype=float)
    frame = pd.to_numeric(df["frame"], errors="coerce").to_numpy(dtype=float)
    if "segment_index" in df.columns:
        segment = pd.to_numeric(df["segment_index"], errors="coerce").fillna(0)
        segment = segment.to_numpy(dtype=float)
    else:
        segment = np.zeros(n)

    order = np.lexsort((frame, segment, track))  # by track, segment, then frame
    tr, sg, fr, t = track[order], segment[order], frame[order], time[order]
    keyed = np.isfinite(tr) & np.isfinite(fr) & (sg >= 0)
    # link[i]: sorted rows i and i+1 are consecutive frames of one track segment
    link = (
        keyed[:-1] & keyed[1:] & (tr[:-1] == tr[1:]) & (sg[:-1] == sg[1:])
        & (fr[1:] - fr[:-1] == 1)
    )
    has_prev = np.concatenate([[False], link])
    has_next = np.concatenate([link, [False]])
    rows = np.arange(n)
    hi = np.where(has_next, np.minimum(rows + 1, n - 1), rows)
    lo = np.where(has_prev, np.maximum(rows - 1, 0), rows)
    v = value[order]
    with np.errstate(divide="ignore", invalid="ignore"):
        dt = t[hi] - t[lo]
        dvdt = (v[hi] - v[lo]) / dt
    dvdt[~(has_prev | has_next) | ~(dt > 0)] = np.nan
    out = np.full(n, np.nan)
    out[order] = dvdt
    return out
