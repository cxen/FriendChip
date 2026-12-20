"""Violin figures that compare one measurement over many chambers.

A violin here is the mean of its chambers' own histograms, so a chamber counts
once however many observations it holds, and each chamber's median is drawn on it
as a dot. Every violin of a figure is drawn to the same greatest width: its shape
is read, never its area. `growth_significance` draws the growth rates with it.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from .plotting import PLOT_DPI, _apply_plot_style, _save_figure_atomic

#: A chamber with fewer observations than this in a group is not drawn there: its
#: histogram is mostly noise and would count as much as a full chamber's.
VIOLIN_MIN_OBSERVATIONS = 200

#: Standard deviation, in bins, of the Gaussian that smooths a violin's outline.
VIOLIN_SMOOTHING_BINS = 1.5

#: The middle share of a violin that is drawn; the rest is its two thin tips.
VIOLIN_SPAN = 0.99

#: Room left above and below the longest violin of a panel, as a share of its range.
_PANEL_MARGIN = 0.03

#: Greatest half width of a violin and the step between two of one level, in levels.
_STEP = 0.9
_FILL = 0.47
_LONE_HALF_WIDTH = 0.30
#: Sideways step between the dots of two chambers on a violin drawn alone.
_DOT_STEP = 0.05

_INK = "#222222"


class BinnedValues(NamedTuple):
    """One chamber's values of one group, counted on a fixed grid."""

    #: The grid index of ``counts[0]``: that bin is centred on ``first * width``.
    first: int
    counts: np.ndarray
    median: float
    mean: float

    @property
    def n(self) -> int:
        return int(self.counts.sum())


class Violin(NamedTuple):
    """One violin's outline: bin centres and the density there."""

    at: np.ndarray
    density: np.ndarray


class ViolinPanel(NamedTuple):
    """One panel: per level, each group's chambers (``{chamber: its values}``)."""

    title: str
    xlabel: str
    levels: Sequence[str]
    cells: Sequence[Sequence[Mapping[int, BinnedValues]]]
    limits: tuple[float, float]


def bin_values(values: Any, width: float) -> BinnedValues | None:
    """Count values on the grid of multiples of *width*; None when none is finite.

    Args:
        values: One chamber's values of one group; anything not finite is dropped.
        width: The bin width, in the values' unit. The bins are centred on its
            multiples, so values rounded to it lose nothing.
    """
    held = np.asarray(values, dtype=float)
    held = held[np.isfinite(held)]
    if held.size == 0:
        return None
    index = np.rint(held / width).astype(np.int64)
    first = int(index.min())
    return BinnedValues(
        first, np.bincount(index - first), float(np.median(held)), float(held.mean())
    )


def drawn_chambers(
    chambers: Mapping[int, BinnedValues],
) -> dict[int, BinnedValues]:
    """The chambers a violin is made of: those with enough observations.

    Args:
        chambers: ``{chamber: its values}`` of one group at one level.
    """
    return {
        key: held
        for key, held in sorted(chambers.items())
        if held.n >= VIOLIN_MIN_OBSERVATIONS
    }


def chamber_violin(chambers: Mapping[int, BinnedValues], width: float) -> Violin | None:
    """The violin of one group at one level, each chamber counting once; None when
    no chamber has enough observations.

    Args:
        chambers: ``{chamber: its values}``; `drawn_chambers` picks those used.
        width: The bin width the values were counted with.
    """
    from scipy.ndimage import gaussian_filter1d

    held = list(drawn_chambers(chambers).values())
    if not held:
        return None
    pad = math.ceil(4 * VIOLIN_SMOOTHING_BINS) + 1
    low = min(c.first for c in held) - pad
    high = max(c.first + len(c.counts) for c in held) + pad
    mean = np.zeros(high - low)
    for c in held:
        start = c.first - low
        mean[start : start + len(c.counts)] += c.counts / c.n / width
    density = gaussian_filter1d(
        mean / len(held), VIOLIN_SMOOTHING_BINS, mode="constant"
    )
    share = np.cumsum(density) / density.sum()
    tip = (1.0 - VIOLIN_SPAN) / 2.0
    ends = slice(
        int(np.searchsorted(share, tip)), int(np.searchsorted(share, 1.0 - tip)) + 1
    )
    return Violin((np.arange(low, high) * width)[ends], density[ends])


def violin_limits(violins: Sequence[Violin]) -> tuple[float, float]:
    """The y range that holds every one of these violins whole.

    Args:
        violins: The violins that share the range; at least one.
    """
    low = min(float(v.at[0]) for v in violins)
    high = max(float(v.at[-1]) for v in violins)
    room = _PANEL_MARGIN * ((high - low) or 1.0)
    return low - room, high + room


def tint(colour: str, strength: float) -> tuple[float, float, float]:
    """*colour* mixed with white.

    Args:
        colour: Any matplotlib colour.
        strength: 1 is the colour itself, 0 is white.
    """
    from matplotlib.colors import to_rgb

    red, green, blue = (1.0 - strength * (1.0 - part) for part in to_rgb(colour))
    return red, green, blue


def draw_violins(
    path: Path,
    *,
    title: str,
    ylabel: str,
    groups: Sequence[tuple[str, Any]],
    panels: Sequence[ViolinPanel],
    width: float,
    join_levels: bool,
) -> None:
    """Draw one figure: the panels side by side, per level one violin per group.

    With several groups a line joins one chamber's dots across them. With one
    group the dots of a level are other chambers than the next level's, so no line
    joins two of them; ``join_levels`` joins the median of each level's dots.

    Args:
        path: The PNG to write (atomically).
        title: The figure's title.
        ylabel: The y label, on the first panel.
        groups: ``(legend name, colour)`` of each group, in drawing order.
        panels: The panels, left to right.
        width: The bin width the values were counted with.
        join_levels: Whether the levels are ordered numbers, so that a line over them
            means something. Read only with one group.
    """
    from matplotlib.figure import Figure
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    alone = len(groups) == 1
    n_levels = max(len(p.levels) for p in panels)
    per_panel = max(3.6, 1.0 + n_levels * max(1.0, 0.33 * len(groups)))
    fig = Figure(figsize=(per_panel * len(panels) + 0.4, 6.6), layout="constrained")
    # The legend has a row of its own: at the figure's foot it would share the line
    # that names the chambers left out (`_stamp_active_scope`).
    grid = fig.add_gridspec(2, len(panels), height_ratios=(1.0, 0.06))
    axes = [fig.add_subplot(grid[0, column]) for column in range(len(panels))]
    key = fig.add_subplot(grid[1, :])
    key.set_axis_off()
    step = _STEP / len(groups)
    half = _LONE_HALF_WIDTH if alone else step * _FILL
    for column, (ax, panel) in enumerate(zip(axes, panels, strict=True)):
        ticks = []
        middles: list[tuple[float, float]] = []
        for x, (level, cells) in enumerate(zip(panel.levels, panel.cells, strict=True)):
            spots = [x + (g - (len(groups) - 1) / 2) * step for g in range(len(groups))]
            dots: dict[int, list[tuple[float, float]]] = {}
            for spot, (_name, colour), chambers in zip(
                spots, groups, cells, strict=True
            ):
                violin = chamber_violin(chambers, width)
                if violin is None:
                    continue
                reach = half * violin.density / violin.density.max()
                ax.fill_betweenx(
                    violin.at,
                    spot - reach,
                    spot + reach,
                    facecolor=colour,
                    edgecolor="black",
                    linewidth=0.9,
                    zorder=3,
                )
                for chamber, held in drawn_chambers(chambers).items():
                    dots.setdefault(chamber, []).append((spot, held.median))
            for place, chamber in enumerate(sorted(dots)):
                shift = (place - (len(dots) - 1) / 2) * _DOT_STEP if alone else 0.0
                xs, ys = zip(*dots[chamber], strict=True)
                ax.plot(
                    [at + shift for at in xs],
                    ys,
                    color=_INK,
                    linewidth=0 if alone else 0.8,
                    marker="o",
                    markersize=5 if alone else 4.2,
                    markerfacecolor="white",
                    markeredgecolor=_INK,
                    markeredgewidth=0.9,
                    zorder=5,
                )
            if alone and dots:
                middles.append((x, float(np.median([d[0][1] for d in dots.values()]))))
            ticks.append(f"{level}\nn={len(dots)}")
        if join_levels and alone and middles:
            ax.plot(*zip(*middles, strict=True), color=_INK, linewidth=1.4, zorder=4)
        ax.set_xticks(range(len(ticks)), ticks)
        ax.set_xlim(-0.55, n_levels - 0.45)
        _apply_plot_style(
            ax,
            xlabel=panel.xlabel,
            ylabel=ylabel if column == 0 else None,
            title=panel.title or None,
            y_from_zero=False,
        )
        ax.axhline(0.0, color="#bdbdbd", linewidth=1, zorder=0)
        ax.grid(axis="y", color="#eeeeee", linewidth=0.7)
        ax.set_axisbelow(True)
        ax.set_ylim(*panel.limits)
    fig.suptitle(title, fontsize=15, fontweight="bold")
    handles: list[Any] = (
        []
        if alone
        else [
            Patch(facecolor=colour, edgecolor="black", linewidth=0.9, label=name)
            for name, colour in groups
        ]
    )
    handles.append(
        Line2D(
            [],
            [],
            color=_INK,
            marker="o",
            markerfacecolor="white",
            linewidth=0 if alone else 0.8,
            label="chamber median",
        )
    )
    if alone and join_levels:
        handles.append(
            Line2D([], [], color=_INK, linewidth=1.4, label="median of chambers")
        )
    key.legend(
        handles=handles, loc="center", ncols=len(handles), frameon=False, fontsize=11
    )
    _save_figure_atomic(fig, path, dpi=PLOT_DPI)
