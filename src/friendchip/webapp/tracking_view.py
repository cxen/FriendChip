"""Tracking Viewer back end: lineage stacks, genealogy queries and frame rendering.

A *stack* is the ``labels`` dataset of one ``tracking_strack.h5`` — planes × H × W,
each pixel holding the id of the track drawn there (0 = background) — together with
the lineage table written beside it. The webapp's slider sends **stack indices**; the
table's ``frame`` column holds **frame numbers**. :class:`FrameIndex` converts between
the two (identity on legacy outputs), and every per-cell value is keyed by the id the
label stack carries (``label_stack_ids``), so a segment the jump gate renumbered still
colours the label it was measured on.

- :func:`discover_viewer_datasets` walks ``<source>/Tracking/PosNN/<channel>[/<split>]/
  lineage/`` into :class:`LineageStack` objects and pairs GFP with mCherry per split
  into :class:`ChannelPairOverlay` objects.
- :class:`ViewerSession` holds them for the webapp: at most one stack resident in
  memory, a per-plane display-window cache, and the JSON payloads of
  ``/api/tracking/*``.
- :func:`render_viewer_png` draws one plane: the stretched image, a per-cell fill
  (hashed colours, or a table column on a channel-tinted ramp), cell outlines, the
  lineage / daughter-subtree / selected-cell highlights and centroid dots.
- :func:`lineage_tree_payload` lays one lineage out for the 3-D cladogram.

pandas, h5py and PIL are imported inside the functions that need them, so importing
this module loads none of them (``server._preload_native_extensions`` relies on it).

Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan): a tracking viewer
that draws the lineage stack with per-cell colours, outlines and lineage highlights.
Written for FriendChip from a behaviour specification; see THIRD_PARTY_NOTICES.
"""

from __future__ import annotations

import colorsys
import io
import math
import threading
from collections.abc import Iterable, Mapping, Sequence
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np

from friendchip.io.splits import tracking_channel_names
from friendchip.runners._helpers import (
    FrameIndex,
    _is_fluor_channel,
    _parse_position_index,
    channel_color_map,
    channel_display_order,
    channel_legend,
    channel_lineages,
    experiment_colour_preset,
    fluorophore_colour,
    label_stack_ids,
    lineage_files,
    load_frame_index,
    position_styles,
    skipped_cell_props_refusal,
)

# ── table vocabulary ──────────────────────────────────────────────────────────
# The lineage files are located through the lineage-output door.

#: The column the ``growth`` fill mode colours (and the only one smoothing applies to).
GROWTH_FILL_COLUMN = "growth_rate_sliding_window"
#: Columns a cell can be coloured by, in menu order (the JS ``FILL_LABELS`` mirror it).
FILL_COLUMN_CANDIDATES = (
    GROWTH_FILL_COLUMN,
    "growth_rate_all_windows",
    "growth_rate_perHour",
    "area",
    "intensity_mean",
    "minor_axis_length",
    "major_axis_length",
)
#: Rates that can be negative: drawn on the diverging (shrink-red) ramp.
SIGNED_FILL_COLUMNS = frozenset({GROWTH_FILL_COLUMN, "growth_rate_all_windows"})

_NUMERIC_TABLE_COLUMNS = (
    "frame",
    "labelID",
    "trackID",
    "source_trackID",
    "lineageID",
    "trackID_mother",
    "trackID_d1",
    "trackID_d2",
    "split",
)
#: Payload rows list these first (when present), then every other column in table order.
ROW_COLUMN_ORDER = (
    "channel",
    "globalID",
    "frame",
    "labelID",
    "trackID",
    "lineageID",
    "trackID_mother",
    "trackID_d1",
    "trackID_d2",
    "split",
    "first_frame",
    "last_frame",
    "x",
    "y",
    "area",
    "intensity_mean",
    "minor_axis_length",
    "major_axis_length",
    "growth_rate_perHour",
    "growth_rate_perHour_neg",
    "growth_rate_sliding_window",
    "rmse",
)
ROW_LIMIT = 1500
_WINDOW_CACHE_LIMIT = 4096

# ── colour vocabulary (an output format: the JS legend ``TV_PALETTE`` mirrors it) ──

# Colour follows the cell's ROLE, never the fluorophore: each
# dataset carries the tints of ITS position's cells, from the sample sheet
# (`_position_tints`). A channel with no declared role falls back
# to its fluorophore's own colour (`fluorophore_colour`), as every figure does.
NEUTRAL_HEX = "#808080"
SHRINK_HEX = "#8b0000"
NO_VALUE_SIGNED_RGB = (70, 70, 70)
NO_VALUE_RGB = (24, 24, 24)
CELL_EDGE_RGB = (214, 28, 118)
SELECTED_RGB = (255, 214, 0)
SELECTED_EDGE_RGB = (255, 60, 40)
LINEAGE_WASH_RGB = (30, 144, 255)
LINEAGE_EDGE_RGB = (186, 222, 255)
#: (fill, outline) per daughter subtree, cycling: magenta, green, orange, purple.
SUBTREE_RGB_PAIRS = (
    ((255, 64, 160), (255, 200, 228)),
    ((60, 220, 130), (200, 255, 220)),
    ((255, 150, 40), (255, 226, 180)),
    ((190, 120, 255), (228, 210, 255)),
)
_LINEAGE_WASH_WEIGHT = 0.48
_SUBTREE_WEIGHT = 0.72


# ── small value helpers ───────────────────────────────────────────────────────


def _bounded_int(value: Any, low: int, high: int) -> int:
    """``int(float(value))`` clamped to ``[low, high]``; unparseable → ``low``."""
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        number = low
    return max(low, min(high, number))


def _query_flag(value: Any, default: bool = True) -> bool:
    """A query-string boolean: missing → ``default``; ``0/false/no/off`` → False."""
    if value is None:
        return default
    return str(value).strip().lower() not in {"0", "false", "no", "off"}


def _canonical_channel(value: Any, channels: Sequence[str] = ()) -> str:
    """The name in ``channels`` (a pair's two channel names) that the client's
    spelling means, matched case-insensitively, else ``""``. Any fluorophore:
    it used to know only GFP and mCherry."""
    key = str(value or "").strip().lower()
    if not key:
        return ""
    if key == "mch":  # acquisition-level: the lab's short spelling of mCherry
        key = "mcherry"
    return next((c for c in channels if c.lower() == key), "")


def _positive_id(value: Any) -> int | None:
    """A track/lineage id from a table cell: truncated to int, None unless > 0."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    ident = int(number)
    return ident if ident > 0 else None


def _json_scalar(value: Any) -> Any:
    """One table cell as a JSON-safe value (missing → None; numpy → Python)."""
    import pandas

    if isinstance(value, np.ndarray):
        return value.tolist()
    if value is None or (np.ndim(value) == 0 and bool(pandas.isna(value))):
        return None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    return value


def _row_columns(df: Any) -> list[str]:
    """Payload column order; an empty frame has none."""
    if df.empty:
        return []
    first = [c for c in ROW_COLUMN_ORDER if c in df.columns]
    return first + [c for c in df.columns if c not in first]


def _json_records(df: Any, limit: int = ROW_LIMIT) -> list[dict[str, Any]]:
    """The first ``limit`` rows of ``df`` as JSON objects in payload column order."""
    columns = _row_columns(df)
    if not columns:
        return []
    head = df.iloc[:limit].loc[:, columns]
    return [
        {c: _json_scalar(v) for c, v in zip(columns, row, strict=True)}
        for row in head.itertuples(index=False, name=None)
    ]


def _chain(parts: Iterable[Iterable[Any]]) -> list[Any]:
    """Concatenate lists, in order."""
    return [item for part in parts for item in part]


def _first_non_null(rows: Any, column: str) -> Any:
    if column not in rows.columns:
        return None
    present = rows[column].dropna()
    return _json_scalar(present.iloc[0]) if not present.empty else None


def _pick_lineage_table(lineage_dir: Path) -> Path | None:
    """The gated ``_updated`` table while it is current, else the raw one, else None."""
    table = lineage_files(lineage_dir).updated_or_raw()
    return table if table.exists() else None


def _table_header(csv_path: Path | None) -> list[str]:
    """Column names of a lineage table without reading its body ([] if unreadable)."""
    if csv_path is None:
        return []
    import pandas

    try:
        return [str(c) for c in pandas.read_csv(csv_path, nrows=0).columns]
    except (OSError, ValueError):
        return []


def _with_channel_column(rows: Any, channel: str) -> Any:
    """``rows`` with a leading ``channel`` column (replacing any existing one)."""
    out = rows.drop(columns=["channel"], errors="ignore").copy()
    out.insert(0, "channel", channel)
    return out


def _mtime_ns(path: Path) -> int | None:
    try:
        return Path(path).stat().st_mtime_ns
    except OSError:
        return None


# ── discovery ─────────────────────────────────────────────────────────────────


def discover_viewer_datasets(source_dir: Path | str) -> list[Any]:
    """Every viewable stack under ``<source_dir>/Tracking``, then two-strain overlays.

    Positions (``Pos*``) and channel directories are visited in code-point order. A
    channel with ``lineage/<h5>`` directly is one unsplit stack; otherwise each of its
    sub-directories with ``lineage/<h5>`` is one split stack. Per position, a split
    label present for exactly two fluorescence channels — any names, it used to be
    the literal ``GFP`` and ``mCherry`` — also gets an overlay, its
    channels in the position's cell-type order (`channel_display_order`: the
    prototroph first). Ids ``d0, d1, …`` are consecutive in creation order; a stack
    or overlay that cannot be built is skipped without taking one.

    Args:
        source_dir: The experiment's source directory; ``Tracking/`` under it is
            walked and its sample sheet read for the cell-type order. An absent
            ``Tracking/`` gives an empty list.
    """
    root = Path(source_dir) / "Tracking"
    if not root.is_dir():
        return []
    styles, fallback = _experiment_styles(Path(source_dir))
    found: list[Any] = []
    positions = sorted(
        (p for p in root.iterdir() if p.is_dir() and p.name.startswith("Pos")),
        key=lambda p: p.name,
    )
    for pos_dir in positions:
        by_split: dict[tuple[str, str], LineageStack] = {}
        # Channels and splits through `io.splits`' one exclude sets: a hand-rolled
        # walk listed a `lineage --test` leftover (`<Channel>/Verifications/`) as a
        # split, and paired it into an overlay.
        for channel in tracking_channel_names(pos_dir):
            try:
                lineages = channel_lineages(pos_dir, channel)
            except OSError:
                continue
            # The unsplit stack when there is one, else each split's.
            unsplit = [lin for lin in lineages if lin.split is None]
            if unsplit and unsplit[0].tracks_h5.exists():
                stack = _try_stack(
                    f"d{len(found)}", unsplit[0].tracks_h5, pos_dir.name, channel, ""
                )
                if stack is not None:
                    found.append(stack)
                    by_split[(channel, "")] = stack
                continue
            for lin in lineages:
                if lin.split is None or not lin.tracks_h5.exists():
                    continue
                label = f"{channel}/{lin.split}"
                stack = _try_stack(
                    f"d{len(found)}", lin.tracks_h5, pos_dir.name, label, lin.split
                )
                if stack is not None:
                    found.append(stack)
                    by_split[(channel, lin.split)] = stack
        style = styles.get(_parse_position_index(pos_dir.name) or -1) or fallback
        for split in sorted({sp for (_name, sp) in by_split}):
            names = [
                n for (n, sp) in by_split if sp == split and _is_fluor_channel(n)
            ]
            if len(names) != 2:
                continue
            first, second = channel_display_order(sorted(names), style)
            try:
                found.append(
                    ChannelPairOverlay(
                        f"d{len(found)}",
                        by_split[(first, split)],
                        by_split[(second, split)],
                    )
                )
            except ValueError:
                continue
    return found


def _try_stack(
    dataset_id: str, h5_path: Path, pos: str, label: str, split: str
) -> LineageStack | None:
    lineage_dir = h5_path.parent
    try:
        return LineageStack(
            dataset_id,
            lineage_dir,
            h5_path,
            _pick_lineage_table(lineage_dir),
            pos=pos,
            channel=label,
            split=split,
        )
    except Exception:  # noqa: BLE001 - boundary
        # A stack that cannot be opened (bad h5, no labels, wrong rank) is not
        # viewable; the scan lists the rest rather than failing the Scan button.
        return None


# ── the single-channel stack ──────────────────────────────────────────────────


class LineageStack:
    """One channel (and split) of one position: a label stack and its lineage table.

    Construction opens the h5 for its shape and reads only the table's header; the
    table itself, its genealogy and the per-cell value lookups are built on first use
    and kept for the object's lifetime.
    """

    is_composite = False
    has_labels = True

    def __init__(
        self,
        dataset_id: str,
        lineage_dir: Path | str,
        h5_path: Path | str,
        csv_path: Path | str | None,
        pos: str = "",
        channel: str = "",
        split: str = "",
        *,
        smooth: bool = True,
        smooth_window: int = 3,
        smooth_method: str = "moving_average",
        smooth_min_periods: int = 1,
    ) -> None:
        import h5py

        self.dataset_id = str(dataset_id)
        self.lineage_dir = Path(lineage_dir)
        self.h5_path = Path(h5_path)
        self.csv_path = Path(csv_path) if csv_path else None
        #: Why this stack has no size, intensity or growth to show, or None: lineage
        #: built its table with `lineage.skip_cell_props` on. The tracks
        #: and masks are still this run's, so the stack is shown, and from the table
        #: lineage wrote: an `_updated` one beside it is an earlier run's.
        self.cell_props_note = (
            skipped_cell_props_refusal([self.csv_path])
            if self.csv_path is not None else None
        )
        raw_table = lineage_files(self.lineage_dir).raw_csv
        if self.cell_props_note and raw_table.is_file():
            self.csv_path = raw_table
        self.pos = str(pos or "")
        self.channel = str(channel or "")
        base, _, after_slash = self.channel.partition("/")
        self.channel_base = base
        self.split = str(split) if split else after_slash
        # Growth-fill smoothing over each track's planes (see _smooth_planes).
        self.smooth = bool(smooth)
        self.smooth_window = max(1, int(smooth_window))
        self.smooth_method = str(smooth_method)
        self.smooth_min_periods = max(1, int(smooth_min_periods))

        with h5py.File(self.h5_path, "r") as fh:
            if "labels" not in fh:
                raise ValueError(f"'labels' dataset not found in {self.h5_path}")
            shape = tuple(fh["labels"].shape)
            if len(shape) != 3:
                raise ValueError(f"Expected labels shape (frames, h, w), got {shape}")
            self.has_images = "images" in fh
        self.frames, self.height, self.width = (int(n) for n in shape)
        self.columns = _table_header(self.csv_path)
        self._table: Any = None
        self._genealogy: dict[str, dict[int, Any]] | None = None
        self._per_plane: dict[
            str, tuple[dict[tuple[int, int], float], dict[str, Any]]
        ] = {}

    @cached_property
    def frame_index(self) -> FrameIndex:
        return load_frame_index(self.h5_path)

    @property
    def display_name(self) -> str:
        if self.pos and self.channel:
            return f"{self.pos} / {self.channel}"
        return self.lineage_dir.name

    def has_growth_column(self) -> bool:
        return GROWTH_FILL_COLUMN in self.columns

    def fill_columns(self) -> list[str]:
        return [c for c in FILL_COLUMN_CANDIDATES if c in self.columns]

    def growth_count_if_built(self) -> int:
        """The growth values' cell count, or 0 while they have not been built."""
        built = self._per_plane.get(GROWTH_FILL_COLUMN)
        return int(built[1]["count"]) if built is not None else 0

    def descriptor(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "name": self.display_name,
            "pos": self.pos,
            "channel": self.channel,
            "channel_base": self.channel_base,
            "split": self.split,
            "channel_colours": getattr(self, "channel_tints", None),
            "channel_legends": getattr(self, "channel_legends", None),
            "lineage_dir": str(self.lineage_dir),
            "h5_path": str(self.h5_path),
            "csv_path": str(self.csv_path) if self.csv_path is not None else "",
            "frames": self.frames,
            "height": self.height,
            "width": self.width,
            "has_images": self.has_images,
            "has_labels": self.has_labels,
            "has_growth_data": self.has_growth_column(),
            "growth_count": self.growth_count_if_built(),
            "columns": list(self.columns),
            "fill_columns": self.fill_columns(),
            "cell_props_note": self.cell_props_note or "",
            "is_composite": False,
            "source_datasets": [],
        }

    # -- the table ------------------------------------------------------------

    def table(self) -> Any:
        """The lineage table, id columns numeric and ``trackID`` in label-stack ids."""
        if self._table is None:
            import pandas

            if self.csv_path is None or not self.csv_path.exists():
                df = pandas.DataFrame()
            else:
                df = pandas.read_csv(self.csv_path)
                for column in _NUMERIC_TABLE_COLUMNS:
                    if column in df.columns:
                        df[column] = pandas.to_numeric(df[column], errors="coerce")
                if not df.empty and "trackID" in df.columns:
                    df["trackID"] = label_stack_ids(df)
            self._table = df
        return self._table

    def rows_at_frame(self, frame_number: int) -> Any:
        df = self.table()
        if df.empty or "frame" not in df.columns:
            return df.iloc[0:0]
        return df[df["frame"] == frame_number]

    def rows_of_track(self, track: Any) -> Any:
        df = self.table()
        if df.empty or "trackID" not in df.columns:
            return df.iloc[0:0]
        rows = df[df["trackID"] == track]
        return rows.sort_values("frame") if "frame" in rows.columns else rows

    # -- genealogy -------------------------------------------------------------

    def genealogy(self) -> dict[str, dict[int, Any]]:
        """``daughters`` (track → ascending ids), ``lineage_of``, ``members``.

        Read from the distinct (trackID, lineageID, d1, d2) rows in table order: a
        later row overwrites ``lineage_of``, a track listed under two lineages is a
        member of both, and ``daughters`` keeps the order in which each mother first
        gained a daughter.
        """
        if self._genealogy is None:
            df = self.table()
            daughters: dict[int, set[int]] = {}
            lineage_of: dict[int, int] = {}
            members: dict[int, set[int]] = {}
            columns = [
                c
                for c in ("trackID", "lineageID", "trackID_d1", "trackID_d2")
                if c in df.columns
            ]
            if "trackID" in columns:
                distinct = df.loc[:, columns].drop_duplicates()
                for row in distinct.itertuples(index=False, name=None):
                    cell = dict(zip(columns, row, strict=True))
                    track = _positive_id(cell["trackID"])
                    if track is None:
                        continue
                    lineage = _positive_id(cell.get("lineageID"))
                    if lineage is not None:
                        lineage_of[track] = lineage
                        members.setdefault(lineage, set()).add(track)
                    for column in ("trackID_d1", "trackID_d2"):
                        daughter = _positive_id(cell.get(column))
                        if daughter is not None and daughter != track:
                            daughters.setdefault(track, set()).add(daughter)
            self._genealogy = {
                "daughters": {t: sorted(ds) for t, ds in daughters.items()},
                "lineage_of": lineage_of,
                "members": {lin: sorted(ts) for lin, ts in members.items()},
            }
        return self._genealogy

    def daughter_subtrees(self, track: Any) -> list[list[int]]:
        """One pre-order walk per direct daughter (ascending), each with its own
        visited set, so a cycle cannot loop and a shared descendant shows in both."""
        daughters = self.genealogy()["daughters"]
        subtrees: list[list[int]] = []
        for root in daughters.get(track, []):
            visited: set[int] = set()
            walk: list[int] = []
            pending = [root]
            while pending:
                node = pending.pop()
                if node in visited:
                    continue
                visited.add(node)
                walk.append(node)
                pending.extend(reversed(daughters.get(node, [])))
            subtrees.append(walk)
        return subtrees

    def lineage_members(self, track: Any) -> list[int]:
        """Every track of ``track``'s lineage (ascending, itself included)."""
        tree = self.genealogy()
        lineage = tree["lineage_of"].get(track)
        if lineage is None:
            return []
        return list(tree["members"].get(lineage, []))

    # -- per-cell values ---------------------------------------------------------

    def value_at(self, column: str, track: Any, frame: Any) -> float | None:
        """The displayed value of ``column`` for label ``track`` on stack plane ``frame``."""
        values, _ = self._plane_values(column)
        return values.get((int(track), int(frame)))

    def value_stats(self, column: str) -> dict[str, Any]:
        """mean / sd (population) / count / min / max of the displayed values."""
        return dict(self._plane_values(column)[1])

    def _plane_values(
        self, column: str
    ) -> tuple[dict[tuple[int, int], float], dict[str, Any]]:
        built = self._per_plane.get(column)
        if built is None:
            built = self._build_plane_values(column)
            self._per_plane[column] = built
        return built

    def _build_plane_values(
        self, column: str
    ) -> tuple[dict[tuple[int, int], float], dict[str, Any]]:
        """Per (label-stack id, stack index): the column interpolated in frame number.

        Duplicate (track, frame) rows are averaged. A track covers the planes whose
        frame number lies in its [first, last] row frame; a plane between two
        measurements is interpolated linearly in frame number (a gapped export is
        not treated as contiguous), one outside them takes the nearest measurement.
        """
        import pandas

        values: dict[tuple[int, int], float] = {}
        df = self.table()
        if all(c in df.columns for c in ("trackID", "frame", column)):
            cells = pandas.DataFrame(
                {
                    "track": pandas.to_numeric(df["trackID"], errors="coerce"),
                    "frame": pandas.to_numeric(df["frame"], errors="coerce"),
                    "value": pandas.to_numeric(df[column], errors="coerce"),
                }
            ).dropna(subset=["track", "frame"])
            cells = cells.astype({"track": "int64", "frame": "int64"})
            means = cells.groupby(["track", "frame"], sort=True)["value"].mean()
            numbers = _stack_frame_numbers(self.frame_index, self.frames)
            smooth = (
                column == GROWTH_FILL_COLUMN and self.smooth and self.smooth_window > 1
            )
            for track, measured in means.groupby(level="track", sort=True):
                by_frame = measured.droplevel("track")
                if bool(by_frame.isna().all()):
                    continue
                first = int(np.searchsorted(numbers, by_frame.index.min(), side="left"))
                stop = int(np.searchsorted(numbers, by_frame.index.max(), side="right"))
                if stop <= first:
                    continue
                plane_frames = pandas.Index(numbers[first:stop])
                interpolated = by_frame.reindex(
                    by_frame.index.union(plane_frames)
                ).interpolate(method="index", limit_direction="both")
                at_planes = pandas.Series(
                    interpolated.loc[plane_frames].to_numpy(dtype=float)
                )
                if smooth:
                    at_planes = self._smooth_planes(at_planes)
                for offset, value in enumerate(at_planes.to_numpy(dtype=float)):
                    if not np.isnan(value):
                        values[(int(track), first + offset)] = float(value)
        return values, _value_summary(values.values())

    def _smooth_planes(self, series: Any) -> Any:
        """Centred rolling statistic over one track's planes; NaN keeps the raw value."""
        method = self.smooth_method.strip().lower()
        window, min_periods = self.smooth_window, self.smooth_min_periods
        if method == "moving_average":
            rolled = series.rolling(window, center=True, min_periods=min_periods).mean()
        elif method == "median":
            rolled = series.rolling(
                window, center=True, min_periods=min_periods
            ).median()
        elif method in ("ema", "ewm", "exponential"):
            rolled = series.ewm(
                span=window, adjust=False, min_periods=min_periods
            ).mean()
        else:
            return series
        return rolled.fillna(series)


def _value_summary(values: Iterable[float]) -> dict[str, Any]:
    """Statistics of the finite displayed values (a neutral range when there are none)."""
    arr = np.fromiter(values, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return {"mean": 1.0, "sd": 0.0, "count": 0, "min": 0.0, "max": 1.0}
    return {
        "mean": float(np.mean(arr)),
        "sd": float(np.std(arr)),
        "count": int(arr.size),
        "min": float(arr.min()),
        "max": float(arr.max()),
    }


# ── the two-channel overlay ───────────────────────────────────────────────────


class ChannelPairOverlay:
    """The two strain stacks of one position and split, drawn as one picture.

    ``first`` and ``second`` are in the position's cell-type order (the prototroph
    first, `discover_viewer_datasets`): the first draws over the second where both
    drew a cell and is the default focus. Any fluorophores — it was GFP over
    mCherry by name. It owns no table: rows come from the two
    children (tagged with a ``channel`` column), and every per-cell question is
    asked of the child that drew the cell.
    """

    is_composite = True
    has_labels = True

    def __init__(
        self, dataset_id: str, first: LineageStack, second: LineageStack
    ) -> None:
        if (first.height, first.width) != (second.height, second.width):
            raise ValueError(
                f"Cannot overlay {first.display_name} and {second.display_name}: "
                "image dimensions differ."
            )
        self.dataset_id = str(dataset_id)
        self.first = first
        self.second = second
        #: The two channel NAMES, in draw order — the keys of every per-channel dict.
        self.pair: tuple[str, str] = (
            _channel_name(first.channel), _channel_name(second.channel)
        )
        self.pos = first.pos or second.pos
        self.split = first.split or first.channel.partition("/")[2]
        self.channel_base = "+".join(self.pair)
        self.channel = f"{self.channel_base}/{self.split}" if self.split else self.channel_base
        self.frames = min(first.frames, second.frames)
        self.height, self.width = first.height, first.width
        self.has_images = first.has_images or second.has_images
        listed = ["channel", *first.columns]
        self.columns = listed + [c for c in second.columns if c not in listed]
        # The split directory (or the channel directory when unsplit) — not a lineage dir.
        self.lineage_dir = first.lineage_dir.parent
        self.h5_path = Path()
        self.csv_path = None

    @property
    def stacks(self) -> list[tuple[str, LineageStack]]:
        """``[(channel name, stack)]`` in draw order."""
        return [(self.pair[0], self.first), (self.pair[1], self.second)]

    @property
    def frame_index(self) -> FrameIndex:
        return self.first.frame_index

    @property
    def display_name(self) -> str:
        return f"{self.pos} / {self.channel}" if self.pos else self.channel

    def channel_stack(self, channel: Any) -> LineageStack | None:
        """The child for a channel spelling, or None."""
        key = _canonical_channel(channel, self.pair)
        return dict(self.stacks).get(key) if key else None

    def has_growth_column(self) -> bool:
        return self.first.has_growth_column() or self.second.has_growth_column()

    def fill_columns(self) -> list[str]:
        either = set(self.first.fill_columns()) | set(self.second.fill_columns())
        return [c for c in FILL_COLUMN_CANDIDATES if c in either]

    def descriptor(self) -> dict[str, Any]:
        tables = [
            str(s.csv_path) for s in (self.first, self.second) if s.csv_path is not None
        ]
        return {
            "dataset_id": self.dataset_id,
            "name": self.display_name,
            "pos": self.pos,
            "channel": self.channel,
            "channel_base": self.channel_base,
            "split": self.split,
            "channel_colours": getattr(self, "channel_tints", None),
            "channel_legends": getattr(self, "channel_legends", None),
            "lineage_dir": str(self.lineage_dir),
            "channels": list(self.pair),
            "h5_path": f"{self.first.h5_path} | {self.second.h5_path}",
            "csv_path": " | ".join(tables),
            "frames": self.frames,
            "height": self.height,
            "width": self.width,
            "has_images": self.has_images,
            "has_labels": self.has_labels,
            "has_growth_data": self.has_growth_column(),
            "growth_count": (
                self.first.growth_count_if_built() + self.second.growth_count_if_built()
            ),
            "columns": list(self.columns),
            "fill_columns": self.fill_columns(),
            "cell_props_note": " ".join(
                s.cell_props_note for s in (self.first, self.second)
                if s.cell_props_note
            ),
            "is_composite": True,
            "source_datasets": [self.first.dataset_id, self.second.dataset_id],
        }

    def rows_at_frame(self, frame_number: int) -> Any:
        import pandas

        parts = []
        for channel, stack in self.stacks:
            rows = stack.rows_at_frame(frame_number)
            if not rows.empty:
                parts.append(_with_channel_column(rows, channel))
        if not parts:
            return pandas.DataFrame(columns=self.columns)
        return pandas.concat(parts, ignore_index=True)

    def rows_of_track(self, track: Any, channel: Any = "") -> Any:
        import pandas

        key = _canonical_channel(channel, self.pair)
        if key:
            stack = self.channel_stack(key)
            assert stack is not None
            rows = stack.rows_of_track(track)
            if rows.empty:
                return pandas.DataFrame(columns=self.columns)
            return _with_channel_column(rows, key)
        parts = [
            _with_channel_column(stack.rows_of_track(track), name)
            for name, stack in self.stacks
        ]
        return pandas.concat(parts, ignore_index=True).sort_values(["channel", "frame"])

    def daughter_subtrees(self, track: Any, channel: Any = "") -> list[list[int]]:
        stack = self.channel_stack(channel)
        return stack.daughter_subtrees(track) if stack is not None else []

    def lineage_members(self, track: Any, channel: Any = "") -> list[int]:
        stack = self.channel_stack(channel)
        return stack.lineage_members(track) if stack is not None else []


def _stacks_by_channel(dataset: Any) -> list[tuple[str, LineageStack]]:
    """``[("", stack)]`` for a single stack, ``[(name, stack), (name, stack)]``
    for a pair, in its draw order."""
    if dataset.is_composite:
        return dataset.stacks
    return [("", dataset)]


def _h5_signature(dataset: Any) -> Any:
    """What a reload is keyed on: the h5's ``st_mtime_ns`` (a pair: both children's)."""
    if dataset.is_composite:
        return tuple(
            _mtime_ns(stack.h5_path) for _, stack in _stacks_by_channel(dataset)
        )
    return _mtime_ns(dataset.h5_path)


def _read_stack(
    stack: LineageStack, planes: int | None
) -> tuple[np.ndarray | None, np.ndarray]:
    """(images or None, labels) of a whole stack, or of its first ``planes`` planes."""
    import h5py

    pick = slice(None) if planes is None else slice(0, planes)
    with h5py.File(stack.h5_path, "r") as fh:
        labels = np.asarray(fh["labels"][pick])
        images = np.asarray(fh["images"][pick]) if "images" in fh else None
    return images, labels


def _read_plane(
    stack: LineageStack, index: int
) -> tuple[np.ndarray | None, np.ndarray]:
    import h5py

    with h5py.File(stack.h5_path, "r") as fh:
        labels = np.asarray(fh["labels"][index])
        image = np.asarray(fh["images"][index]) if "images" in fh else None
    return image, labels


# ── the webapp session ────────────────────────────────────────────────────────


class ViewerSession:
    """The datasets of one experiment, as the Tracking Viewer's endpoints see them.

    ``source_dir`` is read back by the server to decide whether a cached session
    still belongs to the configured experiment.
    """

    def __init__(
        self,
        datasets: Sequence[Any],
        source_dir: Path | None = None,
        preload: bool = True,
    ) -> None:
        if not datasets:
            raise ValueError("No tracking datasets found.")
        self.datasets: dict[str, Any] = {d.dataset_id: d for d in datasets}
        self.source_dir = source_dir
        # Every dataset (and an overlay's two stacks) carries the tints of ITS
        # position's cells, so fills, the legend and the plot agree
        # and a plate whose positions swap fluorophores colours each position by
        # its own sheet row.
        tints = _position_tints(source_dir, datasets)
        for d in datasets:
            d_tints, d_legends = tints.get(d.pos, ({}, {}))
            for target in (d, getattr(d, "first", None), getattr(d, "second", None)):
                if target is not None:
                    target.channel_tints = d_tints
                    target.channel_legends = d_legends
        self.preload = bool(preload)
        self._lock = threading.Lock()
        self._resident_id: str | None = None
        self._resident: dict[str, tuple[np.ndarray | None, np.ndarray]] | None = None
        self._resident_signature: Any = None
        self._windows: dict[tuple[str, str, int], Any] = {}

    def dataset(self, dataset_id: str) -> Any:
        try:
            return self.datasets[dataset_id]
        except KeyError:
            raise ValueError(f"Unknown dataset: {dataset_id!r}") from None

    def datasets_payload(self) -> dict[str, Any]:
        return {"datasets": [d.descriptor() for d in self.datasets.values()]}

    # -- memory --------------------------------------------------------------

    def preload_dataset(self, dataset_id: str) -> dict[str, Any]:
        """Hold one dataset's planes in memory (reloading if its h5 changed on disk)."""
        dataset = self.dataset(dataset_id)
        if not self.preload:
            with self._lock:
                self._drop_resident()
                self._windows.clear()
            return {
                "dataset_id": dataset_id,
                "cached": False,
                "message": "Preloading disabled.",
            }
        signature = _h5_signature(dataset)
        with self._lock:
            if (
                self._resident_id == dataset_id
                and self._resident is not None
                and self._resident_signature == signature
            ):
                return {
                    "dataset_id": dataset_id,
                    "cached": True,
                    "message": f"{dataset.display_name} already loaded.",
                }
            self._drop_resident()
            limit = dataset.frames if dataset.is_composite else None
            resident = {
                channel: _read_stack(stack, limit)
                for channel, stack in _stacks_by_channel(dataset)
            }
            self._resident_id = dataset_id
            self._resident = resident
            self._resident_signature = signature
        nbytes = sum(
            arr.nbytes for pair in resident.values() for arr in pair if arr is not None
        )
        gib = nbytes / 1024**3
        return {
            "dataset_id": dataset_id,
            "cached": True,
            "cached_gib": gib,
            "message": f"Loaded {dataset.display_name} ({gib:.2f} GiB).",
        }

    def _drop_resident(self) -> None:
        self._resident_id = None
        self._resident = None
        self._resident_signature = None

    def plane_arrays(self, dataset: Any, index: Any) -> tuple[Any, Any]:
        """(image or None, labels) of one plane; for a pair, both as per-channel dicts."""
        index = _bounded_int(index, 0, dataset.frames - 1)
        with self._lock:
            resident = (
                self._resident if self._resident_id == dataset.dataset_id else None
            )
        planes: dict[str, tuple[np.ndarray | None, np.ndarray]] = {}
        for channel, stack in _stacks_by_channel(dataset):
            if resident is not None:
                images, labels = resident[channel]
                planes[channel] = (
                    images[index] if images is not None else None,
                    labels[index],
                )
            else:
                planes[channel] = _read_plane(
                    stack, _bounded_int(index, 0, stack.frames - 1)
                )
        if dataset.is_composite:
            return (
                {channel: pair[0] for channel, pair in planes.items()},
                {channel: pair[1] for channel, pair in planes.items()},
            )
        return planes[""]

    def display_window(
        self, dataset_id: str, channel: str, index: int, image: Any
    ) -> Any:
        """The plane's (lo, hi) stretch window, cached per (dataset, channel, plane)."""
        if image is None:
            return None
        key = (dataset_id, channel, int(index))
        with self._lock:
            if key in self._windows:
                return self._windows[key]
        window = _display_range(image)
        with self._lock:
            if len(self._windows) > _WINDOW_CACHE_LIMIT:
                self._windows.clear()
            self._windows[key] = window
        return window

    # -- payloads ------------------------------------------------------------

    def plane_rows_payload(self, dataset_id: str, frame: Any) -> dict[str, Any]:
        dataset = self.dataset(dataset_id)
        index = _bounded_int(frame, 0, dataset.frames - 1)
        number = dataset.frame_index.to_frame(index)
        rows = dataset.rows_at_frame(number)
        return {
            "dataset_id": dataset_id,
            "frame": index,
            "frame_number": number,
            "rows": _json_records(rows),
            "columns": _row_columns(rows),
        }

    def track_detail_payload(
        self, dataset_id: str, track_id: Any, channel: Any = ""
    ) -> dict[str, Any]:
        dataset = self.dataset(dataset_id)
        if dataset.is_composite:
            chosen = _canonical_channel(channel, dataset.pair) or dataset.pair[0]
            stack = dataset.channel_stack(chosen)
            rows = dataset.rows_of_track(track_id, chosen)
        else:
            chosen = ""
            stack = dataset
            rows = dataset.rows_of_track(track_id)
        navigation = _track_navigation(dataset, rows)
        if rows.empty:
            return {
                "dataset_id": dataset_id,
                "track_id": track_id,
                "channel": chosen,
                "rows": [],
                "columns": [],
                "summary": {},
                "navigation": navigation,
            }
        has_frame = "frame" in rows.columns
        summary = {
            "trackID": track_id,
            "channel": chosen or None,
            "channels": (
                ", ".join(sorted(str(v) for v in rows["channel"].dropna().unique()))
                if "channel" in rows.columns
                else None
            ),
            "frames": int(rows["frame"].nunique()) if has_frame else int(len(rows)),
            "first_frame": _json_scalar(rows["frame"].min()) if has_frame else None,
            "last_frame": _json_scalar(rows["frame"].max()) if has_frame else None,
            "lineageID": _first_non_null(rows, "lineageID"),
            "trackID_mother": _first_non_null(rows, "trackID_mother"),
            "trackID_d1": _first_non_null(rows, "trackID_d1"),
            "trackID_d2": _first_non_null(rows, "trackID_d2"),
            "daughter_tracks": _chain(stack.daughter_subtrees(track_id)),
            "lineage_tracks": stack.lineage_members(track_id),
        }
        return {
            "dataset_id": dataset_id,
            "track_id": track_id,
            "channel": chosen,
            "rows": _json_records(rows),
            "columns": _row_columns(rows),
            "summary": summary,
            "navigation": navigation,
        }

    def pixel_payload(
        self, dataset_id: str, frame: Any, x: Any, y: Any
    ) -> dict[str, Any]:
        dataset = self.dataset(dataset_id)
        index = _bounded_int(frame, 0, dataset.frames - 1)
        col = _bounded_int(x, 0, dataset.width - 1)
        row = _bounded_int(y, 0, dataset.height - 1)
        _, labels = self.plane_arrays(dataset, index)
        if dataset.is_composite:
            channel, track = "", 0
            for name in dataset.pair:
                hit = int(labels[name][row, col])
                if hit > 0:
                    channel, track = name, hit
                    break
        else:
            channel, track = "", int(labels[row, col])
        number = dataset.frame_index.to_frame(index)
        records: list[dict[str, Any]] = []
        if track > 0:
            rows = dataset.rows_at_frame(number)
            if "trackID" in rows.columns:
                keep = rows["trackID"] == track
                if dataset.is_composite:
                    keep &= rows["channel"] == channel
                records = _json_records(rows[keep])
        return {
            "dataset_id": dataset_id,
            "frame": index,
            "frame_number": number,
            "x": col,
            "y": row,
            "track_id": track,
            "channel": channel,
            "rows": records,
        }

    def lineage_tree(
        self, dataset_id: str, track_id: int | None = None
    ) -> dict[str, Any]:
        return lineage_tree_payload(self.dataset(dataset_id), track_id)


# ── image stretch ─────────────────────────────────────────────────────────────


def _is_rgb_plane(arr: np.ndarray) -> bool:
    return arr.ndim == 3 and arr.shape[2] >= 3


def _display_range(arr: Any) -> Any:
    """(lo, hi) = the 1st / 99.8th percentile of the finite values, as float32.

    A flat percentile pair falls back to (min, max); no finite value → None. An RGB
    plane is measured over its first three channels.
    """
    values = np.asarray(arr)
    values = values[..., :3] if _is_rgb_plane(values) else np.squeeze(values)
    values = values.astype(np.float32, copy=False)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return None
    # Scalar q on purpose: a q list makes numpy return float64.
    lo = np.percentile(finite, 1.0)
    hi = np.percentile(finite, 99.8)
    if not hi > lo:
        lo, hi = finite.min(), finite.max()
    return lo, hi


def _stretch_to_uint8(arr: Any, *, window: Any = None) -> np.ndarray:
    """Linear stretch of ``window`` onto 0..255, in float32, truncated to uint8."""
    values = np.asarray(arr).astype(np.float32, copy=False)
    if window is None:
        window = _display_range(values)
    if window is None:
        return np.zeros(values.shape, dtype=np.uint8)
    lo, hi = window
    if not float(hi) > float(lo):
        return np.zeros(values.shape, dtype=np.uint8)
    # The scale is a double, applied as a float32 scalar against the float32 plane.
    scale = 255.0 / (float(hi) - float(lo))
    scaled = np.clip((values - lo) * scale, 0, 255)
    # NaN pixels (the only non-finite left after the clip) draw black.
    return np.nan_to_num(scaled, nan=0.0).astype(np.uint8)


def _display_rgb(arr: Any, *, window: Any = None) -> np.ndarray:
    """One image plane as (H, W, 3) uint8: greyscale stretched, RGB passed through."""
    values = np.asarray(arr)
    if _is_rgb_plane(values):
        rgb = values[..., :3].astype(np.float32)
        finite = rgb[np.isfinite(rgb)]
        if finite.size == 0:
            return np.zeros(rgb.shape, dtype=np.uint8)
        if finite.max() <= 1.5:
            return np.nan_to_num(np.clip(rgb * 255, 0, 255), nan=0.0).astype(np.uint8)
        return _stretch_to_uint8(rgb, window=window)
    grey = _stretch_to_uint8(np.squeeze(values).astype(np.float32), window=window)
    return np.stack([grey, grey, grey], axis=-1)


# ── per-cell colours ──────────────────────────────────────────────────────────


def _hashed_label_rgb(labels: np.ndarray) -> np.ndarray:
    """A fixed pseudo-random colour per label id, computed for every pixel."""
    ids = np.asarray(labels).astype(np.int64)
    out = np.empty((*ids.shape, 3), dtype=np.uint8)
    out[..., 0] = (37 * ids + 53) % 256
    out[..., 1] = (73 * ids + 97) % 256
    out[..., 2] = (109 * ids + 193) % 256
    return out


def _channel_name(channel_label: Any) -> str:
    """A dataset's channel label without its split: ``"GFP/starvedDrug"`` → ``"GFP"``."""
    return str(channel_label or "").partition("/")[0]


def _experiment_styles(source_dir: Path | None) -> tuple[dict[int, Any], Any]:
    """``({position: style}, experiment style)`` from the sample sheet through the
    identity door (`position_styles`, `experiment_colour_preset`), with the
    experiment's own config. Unreadable or absent → ``({}, None)``. Never raises:
    a viewer tint may never fail a page."""
    if source_dir is None:
        return {}, None
    try:
        from friendchip.config.store import DEFAULT_CONFIG_FILENAME, load_config

        # Through the one reader, so a relative source_directory is anchored at
        # the file, not at the server's cwd.
        cfg = load_config(Path(source_dir) / DEFAULT_CONFIG_FILENAME) or None
        return (
            position_styles(Path(source_dir), cfg),
            experiment_colour_preset(Path(source_dir), cfg),
        )
    except Exception:  # noqa: BLE001 - besteffort: a viewer tint may never fail a page
        return {}, None


def _position_tints(
    source_dir: Path | None, datasets: Sequence[Any]
) -> dict[str, tuple[dict[str, str], dict[str, str]]]:
    """``{pos: (colour, legend)}`` per channel NAME of that position's datasets:
    the position's own cell types (`position_styles`), else the experiment's,
    through the one colour door (`channel_color_map` / `channel_legend`). A
    channel the sheet does not describe takes its fluorophore's colour. It used
    to be one experiment-majority table for GFP and mCherry only."""
    styles, fallback = _experiment_styles(source_dir)
    names: dict[str, set[str]] = {}
    for d in datasets:
        for _ch, stack in _stacks_by_channel(d):
            names.setdefault(d.pos, set()).add(_channel_name(stack.channel))
    out: dict[str, tuple[dict[str, str], dict[str, str]]] = {}
    for pos, chans in names.items():
        palette = channel_color_map(styles.get(_parse_position_index(pos) or -1) or fallback)
        out[pos] = (
            {ch: palette.get(ch.lower(), palette.get(ch, fluorophore_colour(ch))) for ch in sorted(chans)},
            {ch: channel_legend(palette, ch) for ch in sorted(chans)},
        )
    return out


def _channel_tint_hex(channel_label: Any, tints: Mapping[str, str] | None = None) -> str:
    """The ramp's base colour for a channel label: its cell type's colour in
    ``tints`` (the dataset's `_position_tints`), else its fluorophore's colour,
    else neutral grey (Phase)."""
    name = _channel_name(channel_label)
    by_lower = {str(k).lower(): v for k, v in (tints or {}).items()}
    if by_lower.get(name.lower()):
        return str(by_lower[name.lower()])
    return fluorophore_colour(name) if _is_fluor_channel(name) else NEUTRAL_HEX


def _shade(hex_colour: str, x: float) -> np.ndarray:
    """``hex_colour`` with its HSV value scaled to 10% + 90%·x."""
    x = float(x)
    x = min(max(x, 0.0), 1.0) if math.isfinite(x) else 0.0
    r, g, b = (int(hex_colour[k : k + 2], 16) / 255.0 for k in (1, 3, 5))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    rgb = colorsys.hsv_to_rgb(h, s, (0.1 + 0.9 * x) * v)
    return np.clip(np.rint(np.asarray(rgb, dtype=np.float64) * 255.0), 0, 255).astype(
        np.uint8
    )


def _value_track_color(
    dataset: Any, column: str, value: Any, stats: dict[str, Any], signed: bool
) -> np.ndarray:
    """The fill colour of one cell's ``value``.

    Signed columns: positive values on the channel ramp, negative on the shrink-red
    ramp, both scaled by max(|min|, |max|, mean + 2·sd). Unsigned: min..max onto the
    channel ramp. A missing value is a flat grey.
    """
    if value is None or not math.isfinite(float(value)):
        return np.asarray(
            NO_VALUE_SIGNED_RGB if signed else NO_VALUE_RGB, dtype=np.uint8
        )
    v = float(value)
    tint = _channel_tint_hex(
        getattr(dataset, "channel", ""), getattr(dataset, "channel_tints", None)
    )
    if signed:
        scale = max(
            abs(stats["min"]), abs(stats["max"]), stats["mean"] + 2 * stats["sd"], 1e-6
        )
        x = min(max(v / scale, -1.0), 1.0)
        return _shade(tint, x) if x >= 0 else _shade(SHRINK_HEX, -x)
    span = stats["max"] - stats["min"]
    x = 0.0 if span <= 0 else min(max((v - stats["min"]) / span, 0.0), 1.0)
    return _shade(tint, x)


def _value_label_colors(
    dataset: Any, labels: np.ndarray, frame: int, column: str
) -> np.ndarray:
    """(H, W, 3) fill colours of every labelled pixel by ``column`` (background 0)."""
    labels = np.asarray(labels)
    out = np.zeros((*labels.shape, 3), dtype=np.uint8)
    ids = np.unique(labels)
    ids = ids[ids > 0]
    if ids.size == 0:
        return out
    stats = dataset.value_stats(column)
    signed = column in SIGNED_FILL_COLUMNS
    colours = np.stack(
        [
            _value_track_color(
                dataset, column, dataset.value_at(column, int(t), frame), stats, signed
            )
            for t in ids
        ]
    )
    foreground = labels > 0
    out[foreground] = colours[np.searchsorted(ids, labels[foreground])]
    return out


# ── drawing primitives ────────────────────────────────────────────────────────


def _cell_edges(labels: np.ndarray) -> np.ndarray:
    """Pixels of a cell with an in-image 4-neighbour of another label (0 included)."""
    labels = np.asarray(labels)
    edges = np.zeros(labels.shape, dtype=bool)
    vertical = labels[1:, :] != labels[:-1, :]
    edges[1:, :] |= vertical
    edges[:-1, :] |= vertical
    horizontal = labels[:, 1:] != labels[:, :-1]
    edges[:, 1:] |= horizontal
    edges[:, :-1] |= horizontal
    return edges & (labels > 0)


def _outline_cells_in(
    rgb: np.ndarray,
    labels: np.ndarray,
    mask: np.ndarray,
    colour: Any,
    *,
    boundaries: np.ndarray | None = None,
) -> None:
    """Paint each cell's own outline inside ``mask`` (touching cells stay separate)."""
    if boundaries is None:
        boundaries = _cell_edges(labels)
    rgb[boundaries & mask] = colour


def _mix(
    rgb: np.ndarray,
    mask: np.ndarray,
    colour: Any,
    colour_weight: float,
    base_weight: float,
) -> None:
    """``trunc(base_weight·base + colour_weight·colour)`` on ``mask``, in double."""
    if not mask.any():
        return
    base = rgb[mask].astype(np.float64)
    paint = np.asarray(colour, dtype=np.float64)
    rgb[mask] = (base_weight * base + colour_weight * paint).astype(np.uint8)


def _draw_highlight(
    rgb: np.ndarray,
    labels: np.ndarray,
    edges: np.ndarray,
    stack: LineageStack,
    track: int,
    *,
    lineage: bool,
    daughters: bool,
) -> None:
    """Lineage wash, daughter subtrees, then the selected cell — on one channel."""
    if lineage:
        members = np.isin(labels, stack.lineage_members(track))
        _mix(
            rgb,
            members,
            LINEAGE_WASH_RGB,
            _LINEAGE_WASH_WEIGHT,
            1.0 - _LINEAGE_WASH_WEIGHT,
        )
        _outline_cells_in(rgb, labels, members, LINEAGE_EDGE_RGB, boundaries=edges)
    if daughters:
        for k, subtree in enumerate(stack.daughter_subtrees(track)):
            fill, outline = SUBTREE_RGB_PAIRS[k % len(SUBTREE_RGB_PAIRS)]
            inside = np.isin(labels, subtree)
            _mix(rgb, inside, fill, _SUBTREE_WEIGHT, 1.0 - _SUBTREE_WEIGHT)
            _outline_cells_in(rgb, labels, inside, outline, boundaries=edges)
    own = labels == track
    if own.any():
        # Literal weights: 1 - 0.82 is not 0.18 in binary.
        _mix(rgb, own, SELECTED_RGB, 0.82, 0.18)
        _outline_cells_in(rgb, labels, own, SELECTED_EDGE_RGB, boundaries=edges)


# ── frame rendering ───────────────────────────────────────────────────────────


def render_viewer_png(
    session: ViewerSession,
    dataset_id: str,
    frame: Any,
    *,
    track_id: Any = None,
    fill_mode: str = "growth",
    show_image: bool = True,
    mask_fill: bool = True,
    mask_borders: bool = True,
    daughter_tracks: bool = True,
    lineage_tracks: bool = False,
    alpha: Any = 0.35,
    selected_channel: Any = "",
    show_centroids: bool = False,
) -> bytes:
    """One stack plane drawn as PNG bytes (see the module docstring for the layers).

    Args:
        session: The viewer session holding the discovered datasets.
        dataset_id: The dataset's id (``d0``, ``d1``, …), a stack or a pair
            overlay.
        frame: The plane as a stack index (not a frame number), clamped into
            range; unparseable reads as 0.
        track_id: The selected track's id; falsy selects nothing.
        fill_mode: The cell fill: ``random`` (hashed colours), ``growth``, or a
            numeric table column; falls back to growth, then random, when the
            data lacks it.
        show_image: Draw the stretched image under the masks; without it the fill
            is opaque on black.
        mask_fill: Fill each cell with its colour.
        mask_borders: Draw cell outlines.
        daughter_tracks: Highlight the selected track's daughter subtrees.
        lineage_tracks: Wash every member of the selected track's lineage.
        alpha: Fill opacity, 0 to 1 (clamped), over the image.
        selected_channel: On a pair overlay, the channel the selected track
            belongs to (any case); blank or unknown means the first channel.
            Ignored for a single stack.
        show_centroids: Stamp a dot at each cell centroid, the selected track's
            in red.
    """
    from PIL import Image

    dataset = session.dataset(dataset_id)
    index = _bounded_int(frame, 0, dataset.frames - 1)
    opacity = min(max(float(alpha), 0.0), 1.0)
    # Without the image the fill is opaque, whether or not the stack has images.
    weight = opacity if show_image else 1.0
    track = int(track_id) if track_id else None
    mode = _resolve_fill_mode(dataset, fill_mode)
    images, labels = session.plane_arrays(dataset, index)
    shape = (dataset.height, dataset.width, 3)

    if not dataset.is_composite:
        if show_image and images is not None:
            window = session.display_window(dataset.dataset_id, "", index, images)
            rgb = _display_rgb(images, window=window)
        else:
            rgb = np.zeros(shape, dtype=np.uint8)
        foreground = labels > 0
        edges = _cell_edges(labels)
        if mask_fill and foreground.any():
            colours = _fill_label_colors(dataset, labels, index, mode)
            _mix(rgb, foreground, colours[foreground], weight, 1.0 - weight)
        if mask_borders and foreground.any():
            rgb[edges] = CELL_EDGE_RGB
        if track is not None:
            _draw_highlight(
                rgb,
                labels,
                edges,
                dataset,
                track,
                lineage=lineage_tracks,
                daughters=daughter_tracks,
            )
        picture = Image.fromarray(rgb)
        if show_centroids:
            _draw_centroids_pil(
                picture, labels, {track} if track is not None else set()
            )
        return _png_bytes(picture)

    layers = []
    if show_image:
        for channel, image in images.items():
            if image is not None:
                window = session.display_window(
                    dataset.dataset_id, channel, index, image
                )
                layers.append(_display_rgb(image, window=window))
    if len(layers) == 2:
        rgb = np.maximum(layers[0], layers[1])
    elif layers:
        rgb = layers[0]
    else:
        rgb = np.zeros(shape, dtype=np.uint8)
    (name_a, stack_a), (name_b, stack_b) = dataset.stacks
    labels_a, labels_b = labels[name_a], labels[name_b]
    cells_a = labels_a > 0
    # The first channel (the prototroph, in cell-type order) wins where both drew a cell.
    cells_b = (labels_b > 0) & ~cells_a
    if mask_fill:
        if cells_a.any():
            colours = _fill_label_colors(stack_a, labels_a, index, mode)
            _mix(rgb, cells_a, colours[cells_a], weight, 1.0 - weight)
        if cells_b.any():
            colours = _fill_label_colors(stack_b, labels_b, index, mode)
            _mix(rgb, cells_b, colours[cells_b], weight, 1.0 - weight)
    edges = {name_a: _cell_edges(labels_a), name_b: _cell_edges(labels_b)}
    outline = edges[name_a] | edges[name_b]
    if mask_borders and outline.any():
        rgb[outline] = CELL_EDGE_RGB
    chosen = _canonical_channel(selected_channel, dataset.pair)
    if track is not None and not chosen:
        chosen = name_a
    if track is not None and chosen:
        _draw_highlight(
            rgb,
            labels[chosen],
            edges[chosen],
            dataset.channel_stack(chosen),
            track,
            lineage=lineage_tracks,
            daughters=daughter_tracks,
        )
    picture = Image.fromarray(rgb)
    if show_centroids:
        for channel in dataset.pair:
            selected = {track} if track is not None and channel == chosen else set()
            _draw_centroids_pil(picture, labels[channel], selected)
    return _png_bytes(picture)


def _png_bytes(picture: Any) -> bytes:
    buffer = io.BytesIO()
    picture.save(buffer, format="PNG")
    return buffer.getvalue()


# ── cladogram payload ─────────────────────────────────────────────────────────


def lineage_tree_payload(dataset: Any, track_id: int | None = None) -> dict[str, Any]:
    """Cladogram trees: one per single stack, a pair's two in its draw order.

    Args:
        dataset: A discovered dataset (a stack or a pair overlay).
        track_id: Keep only this track's lineage in each tree (a tree with none
            of it comes back empty); None lays out every track.
    """
    if dataset.is_composite:
        trees = [
            _single_lineage_tree(stack, name, track_id) for name, stack in dataset.stacks
        ]
    else:
        trees = [
            _single_lineage_tree(
                dataset, dataset.channel_base or dataset.channel, track_id
            )
        ]
    return {"dataset_id": dataset.dataset_id, "frames": dataset.frames, "trees": trees}


# ── FriendChip-own helpers carried over unchanged (rewrite plan §0.3) ─


def _stack_frame_numbers(index: FrameIndex, n_planes: int) -> np.ndarray:
    """Frame number of every stack plane, in plane order (identity on legacy data)."""
    if index.is_absolute:
        assert index.frames is not None
        return np.asarray(index.frames[:n_planes], dtype=np.int64)
    return np.arange(n_planes, dtype=np.int64)


def _track_navigation(dataset: Any, rows: Any) -> dict[str, Any]:
    """Stack-index navigation for a track whose rows carry frame NUMBERS.

    The client's slider is a stack index; ``summary.first_frame``/``last_frame``
    are frame numbers and coincide with it only on legacy data. So the
    conversion happens here, by lookup (a gapped export has no constant offset):
    the first plane at or after the track's first frame, the last plane at or
    before its last, and the first plane after it (where daughters appear).
    ``frame_numbers`` lets the client label its current plane (None = identity).
    """
    index = dataset.frame_index
    numbers = _stack_frame_numbers(index, int(dataset.frames))
    nav: dict[str, Any] = {
        "first_index": None,
        "last_index": None,
        "division_index": None,
        "frame_numbers": [int(v) for v in numbers] if index.is_absolute else None,
    }
    if rows.empty or "frame" not in rows.columns or numbers.size == 0:
        return nav
    frames = rows["frame"].dropna()
    if frames.empty:
        return nav
    first, last = int(frames.min()), int(frames.max())
    first_i = int(np.searchsorted(numbers, first, side="left"))
    last_i = int(np.searchsorted(numbers, last, side="right")) - 1
    if first_i < numbers.size:
        nav["first_index"] = first_i
    if last_i >= 0:
        nav["last_index"] = last_i
    has_daughters = any(
        (_positive_id(rows[c].dropna().iloc[0]) or 0) > 0
        for c in ("trackID_d1", "trackID_d2")
        if c in rows.columns and not rows[c].dropna().empty
    )
    if has_daughters:
        nav["division_index"] = min(last_i + 1, int(numbers.size) - 1)
    return nav


def _label_centroids(labels: np.ndarray) -> dict[int, tuple[float, float]]:
    """Per-label (x, y) centroid (centre of mass) computed from the mask itself.

    Derived from the same ``labels`` being drawn, so the dots always sit on the
    rendered masks — and, being part of the server render, they stay in sync with
    the frame during playback (no per-frame client fetch).
    """
    flat = labels.ravel()
    if flat.size == 0:
        return {}
    maxid = int(flat.max())
    if maxid <= 0:
        return {}
    counts = np.bincount(flat, minlength=maxid + 1)
    rows, cols = np.indices(labels.shape)
    sum_r = np.bincount(
        flat, weights=rows.ravel().astype(np.float64), minlength=maxid + 1
    )
    sum_c = np.bincount(
        flat, weights=cols.ravel().astype(np.float64), minlength=maxid + 1
    )
    out: dict[int, tuple[float, float]] = {}
    for tid in np.nonzero(counts)[0]:
        if tid == 0:
            continue
        c = counts[tid]
        out[int(tid)] = (float(sum_c[tid] / c), float(sum_r[tid] / c))
    return out


def _draw_centroids_pil(img: Any, labels: np.ndarray, selected_ids: set[int]) -> None:
    """Stamp a dot at each cell centroid onto the PIL image; selected track in red."""
    from PIL import ImageDraw

    cents = _label_centroids(labels)
    if not cents:
        return
    draw = ImageDraw.Draw(img)
    for tid, (x, y) in cents.items():
        sel = tid in selected_ids
        r = 4.0 if sel else 2.2
        fill = (255, 59, 48) if sel else (255, 255, 255)
        outline = (255, 242, 168) if sel else (17, 24, 39)
        draw.ellipse(
            [x - r, y - r, x + r, y + r],
            fill=fill,
            outline=outline,
            width=2 if sel else 1,
        )


def _resolve_fill_mode(dataset: Any, fill_mode: str) -> str:
    """Validate the requested fill_mode, degrading gracefully.

    'random' is always valid; 'growth' falls back to random when growth data is
    absent; an explicit numeric column is honoured only if the dataset exposes it,
    else falls back to growth (then random).
    """
    if fill_mode == "random":
        return "random"
    if fill_mode == "growth":
        return "growth" if dataset.has_growth_column() else "random"
    if fill_mode in dataset.fill_columns():
        return fill_mode
    return "growth" if dataset.has_growth_column() else "random"


def _fill_label_colors(
    dataset: Any, labels: np.ndarray, frame: int, fill_mode: str
) -> np.ndarray:
    """Dispatch a resolved fill_mode ('random' | 'growth' | column) to colours."""
    if fill_mode == "random":
        return _hashed_label_rgb(labels)
    column = GROWTH_FILL_COLUMN if fill_mode == "growth" else fill_mode
    return _value_label_colors(dataset, labels, frame, column)


def _single_lineage_tree(
    dataset: LineageStack, channel_label: str, track_id: int | None
) -> dict[str, Any]:
    """Build one channel's lineage tree: tidy-tree x-layout, frame as depth (z).

    Returns ``{channel, nodes, edges}`` where each node is a track's lifespan
    segment ``(x, z0..z1)`` coloured by mean growth, and each edge is a
    mother→daughter connector at the division frame.
    """
    import pandas

    empty = {"channel": channel_label, "nodes": [], "edges": []}
    df = dataset.table()
    if df.empty or "trackID" not in df.columns or "frame" not in df.columns:
        return empty
    cells = df.loc[
        :, [c for c in ("trackID", "frame", GROWTH_FILL_COLUMN) if c in df.columns]
    ].copy()
    cells["trackID"] = pandas.to_numeric(cells["trackID"], errors="coerce")
    cells["frame"] = pandas.to_numeric(cells["frame"], errors="coerce")
    cells = cells.dropna(subset=["trackID", "frame"])
    if cells.empty:
        return empty
    cells["trackID"] = cells["trackID"].astype(int)
    cells["frame"] = cells["frame"].astype(int)

    extent: dict[int, tuple[int, int]] = {
        int(t): (int(g["frame"].min()), int(g["frame"].max()))
        for t, g in cells.groupby("trackID", sort=True)
    }
    growth_mean: dict[int, float] = {}
    if GROWTH_FILL_COLUMN in cells.columns:
        gm = cells.groupby("trackID")[GROWTH_FILL_COLUMN].mean()
        growth_mean = {
            int(t): _json_scalar(v) for t, v in gm.items() if pandas.notna(v)
        }

    cache = dataset.genealogy()
    children: dict[int, list[int]] = cache["daughters"]
    parent_of: dict[int, int] = {}
    for parent, kids in children.items():
        for kid in kids:
            parent_of[kid] = parent

    tracks = set(extent)
    if track_id is not None:
        keep = set(dataset.lineage_members(int(track_id))) or {int(track_id)}
        tracks &= keep
        if not tracks:
            return empty

    all_children = {c for kids in children.values() for c in kids if c in tracks}
    roots = sorted(t for t in tracks if t not in all_children)

    # Each founder lineage occupies its own Y-lane; within a lineage the tidy-tree
    # layout spreads daughters along X and time runs along Z — a genuine 3-D comb.
    x_of: dict[int, float] = {}
    lane_of: dict[int, int] = {}

    def layout_subtree(root: int, lane: int) -> None:
        counter = [0]
        seen: set[int] = set()

        def rec(t: int) -> float:
            if t in x_of:
                return x_of[t]
            seen.add(t)
            lane_of[t] = lane
            kids = [c for c in children.get(t, []) if c in tracks and c not in seen]
            if not kids:
                x = float(counter[0])
                counter[0] += 1
            else:
                xs = [rec(c) for c in kids]
                x = sum(xs) / len(xs)
            x_of[t] = x
            return x

        rec(root)

    for i, r in enumerate(roots):
        layout_subtree(r, i)
    next_lane = len(roots)
    for t in sorted(tracks):  # orphans (cycles / missing roots)
        if t not in x_of:
            x_of[t] = 0.0
            lane_of[t] = next_lane
            next_lane += 1

    nodes = []
    for t in sorted(tracks):
        f0, f1 = extent[t]
        nodes.append(
            {
                "track_id": t,
                "x": x_of[t],
                "lane": lane_of[t],
                "z0": f0,
                "z1": f1,
                "growth": growth_mean.get(t),
                "mother": parent_of.get(t),
                "lineage_id": cache["lineage_of"].get(t),
            }
        )
    edges = []
    for t in sorted(tracks):
        for c in children.get(t, []):
            if c not in tracks:
                continue
            edges.append(
                {
                    "x0": x_of[t],
                    "x1": x_of[c],
                    "z0": extent[t][1],
                    "z1": extent[c][0],
                    "lane": lane_of[t],
                }
            )
    return {
        "channel": channel_label,
        "nodes": nodes,
        "edges": edges,
        "lanes": next_lane,
    }
