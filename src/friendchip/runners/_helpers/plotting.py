"""Matplotlib plotting helpers: headless backend selection, the canonical
FriendChip plot style + DPI, atomic figure save, and the cross-position 95% CI."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import tempfile
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from friendchip.io.tempnames import TEMP_SUFFIX, temp_prefix


# Measured on a co-culture experiment, 2026-09-10.
@contextlib.contextmanager
def deterministic_jitter(seed: int = 0) -> Any:
    """Draw a jittered plot reproducibly, then give numpy its state back.

    ``seaborn.stripplot``/``swarmplot`` offset their points with the LEGACY
    global ``np.random`` state and expose no seed, so two identical runs of
    ``growth_significance`` produced visibly different box-and-strip figures
    while every CSV beside them was byte-identical — measured 2026-09-20 on one
    experiment: 24 of 512 outputs differed, all of
    them PNGs, after the job-ordering half of this defect was fixed. That defeats an [INV-23] ``--baseline`` diff exactly where it
    is meant to work: a figure that changes for no reason is indistinguishable
    from one that changed because the analysis did.

    The state is SAVED and RESTORED rather than seeded once at import, because
    seeding the global generator for the process would silently make every other
    consumer of ``np.random`` — present or future — correlated with the figure
    that happened to be drawn first.

    Args:
        seed: The seed the legacy global `np.random` generator is set to for the
            duration of the block.
    """
    state = np.random.get_state()
    try:
        np.random.seed(seed)
        yield
    finally:
        np.random.set_state(state)


def _ensure_mpl_agg() -> None:
    """Select matplotlib's headless ``Agg`` backend (idempotent).

    Centralises the ``import matplotlib; matplotlib.use("Agg")`` incantation so
    runners that build plots inside functions don't each repeat it. At module
    level the canonical ``matplotlib.use("Agg")`` idiom is kept inline instead —
    a helper call there would break ruff's E402 import-grouping (only the
    literal ``matplotlib.use`` is whitelisted before module-level imports).
    """
    import matplotlib

    matplotlib.use("Agg")


#: PNG text chunk a runner stamps on a figure it KNOWS carries no result — a
#: "not applicable" placeholder, a dose view whose every fit was refused, a line
#: that is zero everywhere. The figure is still written (the output path stays
#: stable, the absence is a stated fact on disk) but `run_stage` leaves it out
#: of the notification: a phone full of blank panels is how a real one gets
#: missed (user, 2026-09-08). Lives in the file, not in a process-level set, so
#: a figure rendered in a worker process is marked all the same.
FIGURE_META_KEY = "friendchip-figure"
_UNINFORMATIVE_PREFIX = "uninformative: "

#: A ceiling on the resolution `_save_figure_atomic` writes at, for the test
#: suite only (the suite sets it). Figures are ~40% of the suite's time
#: and the PNG encode scales with pixels; no test reads a figure's resolution, and
#: text wrapping is decided in inches, not pixels. Unset = no ceiling.
FIGURE_DPI_CAP_ENV = "FRIENDCHIP_FIGURE_DPI_CAP"


def figure_is_uninformative(path: Path | str) -> str | None:
    """The reason a figure was stamped uninformative, or ``None`` (incl. unreadable).

    Args:
        path: A saved figure file; only a PNG can carry the stamp, so any other format
            (or an unreadable file) gives `None`.
    """
    try:
        from PIL import Image

        with Image.open(path) as im:
            text = getattr(im, "text", None) or {}
        value = text.get(FIGURE_META_KEY)
    except Exception:  # noqa: BLE001 - probe: an unreadable file is simply not marked
        return None
    if isinstance(value, str) and value.startswith(_UNINFORMATIVE_PREFIX):
        return value[len(_UNINFORMATIVE_PREFIX) :] or "unstated"
    return None


def _save_figure_atomic(
    fig: Any,
    path: Path | str,
    *,
    uninformative: str | None = None,
    **savefig_kwargs: Any,
) -> None:
    """Write a matplotlib figure to *path* atomically (temp file + os.replace).

    Mirrors the temp-swap pattern used for JSON config writes so a mid-write
    crash never leaves a partial file at the final path.

    ``uninformative=<reason>`` stamps `FIGURE_META_KEY` into a PNG so the
    notification skips it (see `figure_is_uninformative`); other formats carry
    no marker (matplotlib's PDF/SVG writers reject unknown keys).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix or ".png"
    if uninformative and suffix.lower() == ".png":
        meta = dict(savefig_kwargs.get("metadata") or {})
        meta[FIGURE_META_KEY] = _UNINFORMATIVE_PREFIX + str(uninformative)
        savefig_kwargs["metadata"] = meta
    try:
        cap = float(os.environ.get(FIGURE_DPI_CAP_ENV, "").strip() or "nan")
    except ValueError:  # a typo in a shell must not fail every figure save
        cap = float("nan")
    dpi = savefig_kwargs.get("dpi")
    if isinstance(dpi, (int, float)) and dpi > cap:  # NaN compares False
        savefig_kwargs["dpi"] = cap
    # The stamp names the file in its over-budget warning.
    with contextlib.suppress(AttributeError):
        fig._friendchip_save_path = path
    _stamp_active_scope(fig)
    # `<name>.<random>.partial`, not `tmpXXXX<suffix>`: an orphan after a SIGKILL
    # must not match `*.png`. The name no longer carries the format,
    # so savefig is told it from the destination (a caller's own `format` wins).
    fd, tmp = tempfile.mkstemp(
        prefix=temp_prefix(path), suffix=TEMP_SUFFIX, dir=path.parent
    )
    os.close(fd)
    savefig_kwargs.setdefault("format", suffix.lstrip(".").lower())
    try:
        fig.savefig(tmp, **savefig_kwargs)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


PLOT_DPI = 300

# Canonical drug-concentration axis label. Shared by every growth_*
# runner that plots against Cm so the wording + unit can't drift per file
# (plot and output-file naming is uniform across runners). The unit is
# micromolar (µM); update CM_CONCENTRATION_UNIT here to relabel everywhere.
CM_CONCENTRATION_UNIT = "µM"
CM_AXIS_LABEL = f"Chloramphenicol concentration ({CM_CONCENTRATION_UNIT})"

# Canonical growth-rate unit + display labels for the growth-trajectory metric
# columns. Shared so axis labels/titles never leak the raw column name
# (e.g. "growth_rate") and the wording can't drift per runner. Use
# ``metric_label(metric)`` for an axis label (with unit) and
# ``metric_label(metric, units=False)`` for a sentence-case title fragment.
GROWTH_RATE_UNIT = "h⁻¹"
#: Suffix marking a metric that has been divided by its own zero-level mean.
#: `growth_significance` re-runs every analysis under `<metric>_normalised`.
NORMALISED_METRIC_SUFFIX = "_normalised"
#: What a normalised value IS: a ratio, so it has no unit. Stated in place of one
#: rather than left blank, because "Growth rate" with nothing after it reads as a
#: rate whose unit someone forgot.
NORMALISED_METRIC_UNIT = "relative to baseline"
_METRIC_DISPLAY = {
    # The positive-only rate is never the bare "Growth rate": it drops
    # the windows noise pushes below zero and reads a slow channel ~2x high on
    # known truth; the signed all-windows mean is the headline.
    "growth_rate": "Growth rate, positive windows only",
    "growth_rate_all_windows": "Growth rate, all windows",
    # Labelled 'biomass-weighted', never 'population' — the reported
    # rate keeps its label unchanged and gets no new qualifier.
    "growth_rate_biomass_weighted_positive_only": "Growth rate, positive windows only, biomass-weighted",
    "growth_rate_biomass_weighted_all_windows": "Growth rate, all windows, biomass-weighted",
    # d ln N/dt, measured without division calls. 'Cell number', never
    # 'population' (the biomass-weighted rate's wording rule).
    "growth_rate_cell_number_all_windows": "Growth rate, cell number",
    # The unfiltered biomass rate the cell-number rate pairs with.
    "growth_rate_biomass_weighted_whole_channel": "Growth rate, all windows, biomass-weighted, whole channel",
}


def metric_is_normalised(metric: str) -> bool:
    """Is this metric a baseline-normalised RATIO rather than a rate?

    The one door, so a caller cannot forget: a normalised mean of 1 labelled
    ``h⁻¹`` asserts a measured rate of one doubling-equivalent per hour, which is
    both wrong and correct-looking.

    Args:
        metric: A metric column name, e.g. `growth_rate_all_windows` or
            `growth_rate_all_windows_normalised`.
    """
    return str(metric).endswith(NORMALISED_METRIC_SUFFIX)


def metric_unit(metric: str) -> str:
    """The unit string for a metric — dimensionless for a normalised one.

    Args:
        metric: A metric column name; one ending in `_normalised` gets "relative to
            baseline", any other the growth-rate unit `h⁻¹`.
    """
    return NORMALISED_METRIC_UNIT if metric_is_normalised(metric) else GROWTH_RATE_UNIT


def metric_label(metric: str, *, units: bool = True, lower: bool = False) -> str:
    """Human-readable display label for a growth-trajectory metric column.

    ``growth_rate`` -> "Growth rate, positive windows only (h⁻¹)";
    ``growth_rate_all_windows`` -> "Growth rate, all windows (h⁻¹)". Unknown columns fall back to a sentence-case
    de-underscored form. ``units=False`` drops the unit (for title fragments);
    ``lower=True`` lower-cases the first letter (for mid-sentence fragments such as
    ``f"GFP {metric_label(m, lower=True)}"``).

    A ``<metric>_normalised`` column is the same quantity divided by its channel's
    own zero-level mean, so it is DIMENSIONLESS: it reads "Growth rate, normalised
    (relative to baseline)", never ``h⁻¹``. Use :func:`metric_unit` wherever a unit
    is appended by hand; a literal ``GROWTH_RATE_UNIT`` in a label is how the
    normalised family came to publish ratios as rates.

    Args:
        metric: A metric column name (a growth-trajectory column, optionally with the
            `_normalised` suffix).
        units: Append the unit in parentheses (the default); False for a title fragment.
        lower: Lower-case the first letter, for a mid-sentence fragment.
    """
    stem = metric
    normalised = metric_is_normalised(metric)
    if normalised:
        stem = metric[: -len(NORMALISED_METRIC_SUFFIX)]
    base = _METRIC_DISPLAY.get(stem, stem.replace("_", " ").capitalize())
    if normalised:
        base = f"{base}, normalised"
    if lower and base:
        base = base[0].lower() + base[1:]
    return f"{base} ({metric_unit(metric)})" if units else base


def _ci95_across_positions(std: Any, n: Any) -> np.ndarray:
    """95% CI half-width per point using positions as replicates.

    ``std`` is the sample SD (ddof=1) of the per-position values and ``n`` the
    number of contributing positions at each point.  Returns NaN where n < 2
    (a single position carries no spread, so no error bar is drawn).  Used by
    the growth_radius_analysis correlation plots.
    """
    from scipy.stats import t as student_t

    std_a = np.asarray(std, dtype=float)
    n_a = np.asarray(n, dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        sem = std_a / np.sqrt(n_a)
        tcrit = student_t.ppf(0.975, np.maximum(n_a - 1.0, 1.0))
        ci = tcrit * sem
    return np.where(n_a > 1.0, ci, np.nan)


def level_colours(levels: Sequence[Any]) -> dict[Any, Any]:
    """One RGBA per level, by RANK along viridis (never by value: a colour ramp is
    not a dose axis, and a level may be text). Stops at 0.9 of the map so the
    top level is not the near-white yellow end.

    Args:
        levels: The grouping-factor levels in display order (numeric or text); each gets
            a colour by its position in this sequence.
    """
    import matplotlib

    cmap = matplotlib.colormaps["viridis"]
    n = max(len(levels) - 1, 1)
    return {lvl: cmap(0.9 * i / n) for i, lvl in enumerate(levels)}


# A numeric dose ("0", "12") always fits; a factor level ("ICH-M9+2XGlu+2XTE+2XVit")
# does not. Above this many characters the tick labels are wrapped and rotated.
_TICK_WRAP_CHARS = 12
_TICK_ROTATE_CHARS = 16


def wrap_level(text: str, width: int = _TICK_WRAP_CHARS) -> str:
    """Wrap a factor level, breaking at ``+`` component boundaries.

    A medium name is a recipe (``ICH-M9+2XGlu+2XTE+2XVit``), so a plain
    fixed-width wrap splits a component in half (``…+2XT`` / ``E+2XVit``) and the
    label stops being readable as chemistry. Components are packed greedily
    instead, and only a single over-long component falls back to a hard break.

    Args:
        text: One level's label, e.g. a medium recipe whose components are joined by
            `+`.
        width: Target line length in characters (default 12); a line a `+` broke may
            overhang it by one, and an unbreakable token is allowed to overflow.
    """
    import textwrap

    # Strip per component: a packed value is written "A + B", so splitting on "+"
    # leaves the padding attached and the wrapped line starts with a stray space.
    parts = [p.strip() for p in text.split("+") if p.strip()]
    if not parts:
        return text
    # (line, broken_at_a_plus)
    lines: list[tuple[str, bool]] = []
    cur = parts[0]
    for part in parts[1:]:
        if len(cur) + 1 + len(part) > width:
            lines.append((cur, True))
            cur = part
        else:
            cur += "+" + part
    lines.append((cur, False))

    out: list[str] = []
    for line, continued in lines:
        # A component longer than the width wraps at SPACES only. Never split a
        # token: not at a hyphen ("ICH-M9" is one token) and not mid-word — the
        # default break_long_words rendered a strain pairing as "E. coli Δil" /
        # "vA-mCherry", which reads as a different organism. A single unbreakable
        # token is allowed to overflow instead; an unreadable label is worse than
        # a wide one.
        chunks = (
            textwrap.wrap(line, width, break_on_hyphens=False, break_long_words=False)
            if len(line) > width
            else [line]
        ) or [line]
        # The separator goes at the END of a line a "+" actually broke, so the
        # reader sees the recipe carries on ("ICH-M9+2XGlu+" / "2XTE+2XVit").
        # It is allowed to overhang the width by one rather than trigger another
        # wrap, and a HARD break never gets one — that would invent a component
        # boundary that does not exist.
        if continued:
            chunks[-1] += "+"
        out.extend(chunks)
    return "\n".join(out)


# Measured on 20260715: ICH-M9+2XGlu+2XTE+2XVit ran through ICH-M9+TE+Vit.
def fit_category_ticks(ax: Any, labels: Sequence[Any]) -> None:
    """Keep long categorical tick labels legible instead of overlapping.

    Measured on one experiment grouped by medium: one long medium name ran
    straight through its neighbour on the box plot, because the axis was built for
    numeric dose ticks that are never more than a few characters wide.
    Short/numeric labels are left exactly as they were, so a dose experiment's
    figures do not change.

    Args:
        ax: The matplotlib axes whose x tick labels are rewritten (in place).
        labels: The category labels in tick order, one per x position from 0. Nothing
            changes up to 12 characters; above 16 they are also rotated.
    """
    texts = [str(x) for x in labels]
    if not texts:
        return
    longest = max(len(t) for t in texts)
    if longest <= _TICK_WRAP_CHARS:
        return
    wrapped = [wrap_level(t) for t in texts]
    ax.set_xticks(range(len(wrapped)))
    if longest > _TICK_ROTATE_CHARS:
        ax.set_xticklabels(wrapped, rotation=30, ha="right", fontsize=8)
    else:
        ax.set_xticklabels(wrapped, fontsize=8)


def category_figsize(
    labels: Sequence[Any], base: tuple[float, float] = (8.0, 5.0)
) -> tuple[float, float]:
    """Widen a figure so N categorical levels each get room for their label.

    Args:
        labels: The category labels on the x axis. Each gets 1 in of width, or 1.5 in
            when any is over 12 characters, plus 2 in.
        base: The (width, height) in inches to start from; the width is only ever
            widened and the height is returned unchanged.
    """
    n = max(len(labels), 1)
    longest = max((len(str(x)) for x in labels), default=0)
    per = 1.5 if longest > _TICK_WRAP_CHARS else 1.0
    return (max(base[0], n * per + 2.0), base[1])


#: A legend line, in characters: a group's label wider than this is wrapped, so
#: a legend stays a few inches wide whatever the group names.
LEGEND_WRAP_CHARS = 60


def wrap_labels(labels: Iterable[Any], width: int = LEGEND_WRAP_CHARS) -> list[str]:
    """Each label wrapped to ``width`` characters, broken only at spaces: a long
    group name (a level of 166 characters) makes its legend or tick label
    taller, never the saved figure inches wider. A word
    longer than ``width`` (a strain pair, ``A-R``) is kept whole on its line.

    Args:
        labels: The labels, in the order to return them.
        width: The longest line, in characters.
    """
    import textwrap

    return [
        textwrap.fill(str(label), width, break_long_words=False, break_on_hyphens=False)
        for label in labels
    ]


def legend_beside_panels(ax: Any, *, panels: Iterable[Any] | None = None) -> None:
    """Hang ``ax``'s legend outside the panels, at their right, its top on
    ``ax``'s top. Does nothing when ``ax`` has no legend.

    Inside a panel, the legend of a long group name sat on the data or ran past
    the figure's edge. The caller builds the legend, with its labels wrapped,
    and calls this after ``tight_layout``, which then keeps the panels' size;
    saving with ``bbox_inches="tight"`` widens the figure to hold the legend.

    Args:
        ax: The panel whose legend is moved.
        panels: The panels the legend must clear, tick labels and notes included. None
            (a lone panel) starts it 2% of the panel's width to the right.
    """
    legend = ax.get_legend()
    if legend is None:
        return
    x = 1.02
    if panels is not None:
        legend.set_in_layout(False)  # the panels' own extent, without the legend
        edge = max(p.get_tightbbox().x1 for p in panels if p is not None)
        legend.set_in_layout(True)
        x = ax.transAxes.inverted().transform((edge + 6.0, 0.0))[0]
    legend.set_loc("upper left")
    legend.set_bbox_to_anchor((x, 1.0), transform=ax.transAxes)


#: Points between a panel's lowest text and a legend hung below it.
_LEGEND_BELOW_GAP_PT = 6.0


def _legend_below_panel(ax: Any) -> None:
    """Hang ``ax``'s legend below the panel, under its tick labels and x label,
    and grow the figure by the legend's height: the panels keep their size and
    the figure its width. Call after ``tight_layout``.

    A legend of wrapped group names inside the panel covered boxes; beside it,
    it would widen the figure, or squeeze the panel where the save is not
    cropped.
    """
    legend = ax.get_legend()
    fig = ax.figure
    dpi = float(fig.dpi)
    h = float(fig.get_figheight())
    gap = _LEGEND_BELOW_GAP_PT / 72.0
    legend.set_in_layout(False)  # the panel's own extent, without the legend
    bottom = float(ax.get_tightbbox().y0) / dpi
    legend.set_in_layout(True)
    dh = float(legend.get_window_extent().height) / dpi + 2.0 * gap  # gap each side
    for other in fig.axes:
        pos = other.get_position(original=True)
        other.set_position(
            [pos.x0, (pos.y0 * h + dh) / (h + dh), pos.width, pos.height * h / (h + dh)]
        )
    fig.set_figheight(h + dh)
    panel = ax.get_position(original=True)
    legend.set_loc("upper center")
    legend.set_bbox_to_anchor(
        (panel.x0 + panel.width / 2.0, (bottom + dh - gap) / (h + dh)),
        transform=fig.transFigure,
    )


def plot_growth_rate_boxplot(
    df: Any,
    out_path: Path | str,
    *,
    x_col: str,
    y_col: str,
    hue_col: str,
    palette: dict[str, str],
    order: list[Any] | None = None,
    #: Legend/box order of the hue levels; None = order of appearance.
    hue_order: list[Any] | None = None,
    figsize: tuple[float, float] = (8.0, 5.0),
    title: str | None = None,
    xlabel: str | None = None,
    #: The bound grouping axis, used only to default ``xlabel``. Passing it is
    #: how a caller says "label this with whatever we are actually grouped by".
    axis: Any = None,
    ylabel: str = "Growth rate (h⁻¹)",
    zero_line: bool = False,
    legend_title: str | None = None,
    bbox_inches: str | None = None,
) -> bool:
    """Box-and-whisker of growth rate by Cm × channel — the single source for the
    dose-response BW plot produced by both ``growth_model`` and ``growth_movies``.

    These were two near-identical seaborn boxplots in separate runners that could
    drift and both wrote ``growth_rates_bw.png``; routing them through one helper
    keeps the figure identical. Callers still do their own column prep + channel
    label/palette mapping and pass the final ``out_path`` (the filename stays each
    runner's explicit choice). Uses the OO ``Figure`` API (no pyplot global state),
    so it is safe from any caller. Returns ``False`` (nothing written) when seaborn
    is unavailable.

    Parameters mirror the two former implementations so output is byte-equivalent:
    ``legend_title`` ``None`` keeps seaborn's default hue legend (the old
    ``_plot_bw`` look); a string replaces it with that title (the old movies look).
    ``zero_line`` draws the dashed y=0 reference (movies only). ``bbox_inches`` is
    forwarded to ``savefig`` only when set (``"tight"`` for growth_model).

    Args:
        df: The long-format table to plot (a pandas DataFrame), already prepared by the
            caller.
        out_path: Where the figure is saved (atomically); the filename is the caller's
            choice.
        x_col: Column holding the grouping level, drawn along the x axis.
        y_col: Column holding the growth-rate value.
        hue_col: Column holding the channel (or other hue) label.
        palette: Hue label to colour, passed to seaborn.
        order: The x levels in the order to draw them; `None` lets seaborn choose. Also
            the labels `fit_category_ticks` wraps (nothing is wrapped when `None`).
        hue_order: Legend and box order of the hue levels; `None` is the order of
            appearance.
        figsize: Figure size in inches.
        title: Figure title; `None` draws none.
        xlabel: X-axis label; `None` uses `axis_label(axis)`, which gives the default
            dose label when `axis` is `None` too.
        axis: The bound grouping axis (a `GroupAxis`), used only to default `xlabel`.
        ylabel: Y-axis label; one naming a growth rate also anchors the y axis at zero
            (`_apply_plot_style`).
        zero_line: Draw a dashed reference line at y = 0.
        legend_title: `None` keeps seaborn's default hue legend; a string redraws the
            legend with that title.
        bbox_inches: Forwarded to `savefig` only when set (e.g. `"tight"`).
    """
    try:
        import seaborn as sns
    except ImportError:
        return False

    from matplotlib.figure import Figure

    fig = Figure(figsize=figsize)
    ax = fig.subplots()
    sns.boxplot(
        data=df,
        x=x_col,
        y=y_col,
        hue=hue_col,
        palette=palette,
        ax=ax,
        order=order,
        hue_order=hue_order,
    )
    if zero_line:
        ax.axhline(0, color="grey", linestyle="--", linewidth=0.7)
    if legend_title is not None:
        ax.legend(title=legend_title, fontsize=9)
    wrapped = False
    if (legend := ax.get_legend()) is not None:
        # On the legend as drawn, so seaborn's own keeps its look; a short name is
        # left as it was. Unwrapped, a long one set the saved figure's width.
        for text in legend.get_texts():
            label = wrap_labels([text.get_text()])[0]
            wrapped = wrapped or label != text.get_text()
            text.set_text(label)
    # Default the x-label to the BOUND axis, not to Cm. Both callers relied on
    # this default, so every such boxplot read "Chloramphenicol concentration
    # (µM)" under whatever the experiment was actually grouped by — a plot
    # contradicting its own data, and invisible to any source grep because the
    # wrong text was produced by a *default*, not written at the call site.
    # axis=None still yields CM_AXIS_LABEL, so a Cm/unbound run is unchanged.
    if xlabel is None:
        from friendchip.runners._helpers.factors import axis_label

        xlabel = axis_label(axis)
    _apply_plot_style(ax, xlabel=xlabel, ylabel=ylabel, title=title)
    # Long factor levels (medium names) otherwise overlap; numeric doses are
    # short and are left untouched, so a Cm figure is unchanged.
    fit_category_ticks(ax, order if order is not None else [])
    fig.tight_layout()
    if wrapped:
        # Wrapped, the legend is tall and wide enough to cover boxes inside the
        # panel; a short one stays where seaborn put it.
        _legend_below_panel(ax)
    save_kwargs: dict[str, Any] = {"dpi": PLOT_DPI}
    if bbox_inches is not None:
        save_kwargs["bbox_inches"] = bbox_inches
    _save_figure_atomic(fig, out_path, **save_kwargs)
    return True


#: [INV-22] The grouping axis currently being plotted, set by the runner for the
#: duration of a stage. Thread-local, not a module global: the webapp runs stages
#: in a thread of the Flask process, and a leaked axis would mislabel the next
#: stage's figures rather than the current one's — the worst possible failure for
#: a guard whose whole job is labelling.
_ACTIVE_AXIS = threading.local()

#: Words that assert the figure is about a dose of the default axis's drug. Checked against
#: rendered text, which is the one place a source grep cannot look: the wrong
#: label reached figures via a *default*, so it appeared in no call site.
_CM_TEXT = re.compile(r"chloramphenicol|\bCm\b", re.I)  # lab-term-exempt: the guard

#: A y-axis showing a growth rate — the quantity whose zero is meaningful, and so
#: the one whose axis must include it. Matches "Growth rate (h⁻¹)", "Normalised
#: growth rate", "Single-cell growth rate (h⁻¹, signed)" and "Growth rate (1/h)"
#: alike, which is the point: the rule follows the quantity, not the wording.
_GROWTH_RATE_LABEL = re.compile(r"growth rate", re.I)

#: Breathing room below zero on a zero-anchored axis, as a fraction of the span.
#: 0.05 is matplotlib's own default autoscale margin, so a clamped axis gets the
#: same gap an unclamped one would have had and the two look alike.
_ZERO_MARGIN_FRAC = 0.05


def set_active_axis(axis: Any) -> None:
    """Declare the grouping axis for figures drawn from here on (this thread).

    Args:
        axis: The stage's bound grouping axis (a `GroupAxis`, as `group_axis` returns
            it); `None` declares none, which turns the check off.
    """
    _ACTIVE_AXIS.value = axis


def clear_active_axis() -> None:
    """Forget the axis. Called between stages so one cannot leak into the next."""
    _ACTIVE_AXIS.value = None
    _ACTIVE_SCOPE.value = None
    _ACTIVE_SCOPE_WHOLE.value = None
    _ACTIVE_EXCLUSIONS.value = None
    _ACTIVE_REPORTER_EXCLUSIONS.value = None
    _ACTIVE_FOOTNOTE.value = None


#: The analysis scope figures are being drawn for, per thread like
#: the axis. An interface scope's figures carry it ON the figure — the filename
#: alone was lost the moment a figure was copied out of its folder, and an
#: interface figure then read exactly like the whole chamber's.
_ACTIVE_SCOPE = threading.local()


#: The label the figures inside an :func:`active_scope` block use for the
#: channel an ``interface_<R>um`` scope keeps over the whole chamber, per thread
#: like the scope.
_ACTIVE_SCOPE_WHOLE = threading.local()


@contextlib.contextmanager
def active_scope(
    scope: str | None,
    *,
    whole: str | None = None,
    record_dir: Path | None = None,
    legend: Callable[[str], str] | None = None,
):
    """Declare the analysis scope for the figures saved inside the block.

    Args:
        scope: The analysis scope name (`whole_chamber`, `interface_<R>um`,
            `interface_both_<R>um`); `None` or the whole chamber adds no caption. The
            previous scope is restored on exit.
        whole: The label of the channel an ``interface_<R>um`` scope keeps over the
            whole chamber, for the caption. `None` says "partner", unless *record_dir*
            names it.
        record_dir: With *whole* `None`, the ``Growth_rates_analysis/`` directory whose
            ``growth_scopes.json`` names that channel (`io.scopes.unselected_channel`).
            Channels that differ between positions name none.
        legend: How the figures name a channel (`channel_legend` over their
            palette, say), applied to the channel *record_dir* names; `None`
            shows the channel name.
    """
    if whole is None and record_dir is not None:
        whole = _kept_whole_label(scope, Path(record_dir), legend)
    previous = getattr(_ACTIVE_SCOPE, "value", None)
    previous_whole = getattr(_ACTIVE_SCOPE_WHOLE, "value", None)
    _ACTIVE_SCOPE.value = scope
    _ACTIVE_SCOPE_WHOLE.value = whole
    try:
        yield
    finally:
        _ACTIVE_SCOPE.value = previous
        _ACTIVE_SCOPE_WHOLE.value = previous_whole


def _kept_whole_label(
    scope: str | None, record_dir: Path, legend: Callable[[str], str] | None
) -> str | None:
    """The figures' label for the channel *scope* keeps whole at every position,
    from *record_dir*'s scope record; `None` when the scope keeps none, the
    positions keep different ones or no record names it."""
    from friendchip.io.scopes import unselected_channel

    if not scope:
        return None
    try:
        channel = unselected_channel(record_dir, scope)
    except (ValueError, OSError):
        return None
    if not channel:
        return None
    return legend(channel) if legend is not None else channel


def scope_caption(scope: str | None, whole: str | None = None) -> str:
    """``""`` for the whole chamber; in a few words, the cells an interface scope
    shows — per family, since the default ``interface_<R>um`` keeps one channel
    whole and a caption saying only "cells within R" would
    misdescribe it. Why an interface scope is not a distance result is the
    wiki's How to interpret, not the figure's.

    Args:
        scope: The analysis scope name; `None`, empty or a non-interface scope gives
            `""`.
        whole: The figure's label for the channel ``interface_<R>um`` keeps over
            the whole chamber; `None` calls it "partner". Unused for
            ``interface_both_<R>um``, which keeps no channel whole.
    """
    from friendchip.io.scopes import (
        interface_distance,
        is_interface_scope,
        selects_both_channels,
    )

    if not scope or not is_interface_scope(scope):
        return ""
    d = f"{interface_distance(scope):g} µm"
    if selects_both_channels(scope):
        return f"interface scope: cells within {d} of the partner"
    # The label once: a legend's label can be four words ("GFP (role not
    # declared)"), and twice it took half the figure's budget.
    return f"interface scope: cells within {d} of the partner; {whole or 'partner'}: whole chamber"


#: The declared exclusions the figures saved inside an
#: :func:`active_exclusions` block leave out, per thread like the scope:
#: ``(("Pos02", reason), ...)``.
_ACTIVE_EXCLUSIONS = threading.local()

#: The reporter-only exclusions (``acquisition.reporter_excluded_positions``) the
#: figures saved inside an :func:`active_reporter_exclusions` block leave out, per
#: thread like the scope: ``(("Pos10", reason), ...)``.
_ACTIVE_REPORTER_EXCLUSIONS = threading.local()

#: One short note the figures saved inside an :func:`active_footnote` block carry
#: on their foot caption, per thread like the scope ("Level 0 is the
#: reference").
_ACTIVE_FOOTNOTE = threading.local()

#: A stage's own entries on the left-out line, ``((phrase, reason, labels), ...)``,
#: per thread like the footnote they arrive with.
_ACTIVE_LEFT_OUT_ENTRIES = threading.local()


@contextlib.contextmanager
def active_footnote(
    text: str | None,
    *,
    left_out: Iterable[tuple[str, str | None, Sequence[str]]] = (),
):
    """Add *text* to the foot caption of every figure saved inside the block,
    beside the scope and declared-exclusion lines (one door, so the lines never
    overprint). Wrap the figures the note is true of; empty/None is a no-op.
    Blocks nest: a figure's own note inside a run-wide one adds a line below it,
    never replaces it. The caption is not wrapped for you: break a long
    note into lines that fit the figure's width (`wrap_footnote`). The notes and
    the scope line together are held to `FIGURE_NOTE_MAX_WORDS` where the figure
    is stamped: what was computed, what the marks mean, what was left out; the
    why belongs on the analysis's wiki page.

    Args:
        text: The note to add; leading and trailing whitespace is stripped, and empty or
            `None` adds nothing. The previous note is restored on exit.
        left_out: What the stage's own rules leave out, as ``(phrase, reason, labels)``
            entries. They join the one left-out line, labels as given. Nested blocks add
            theirs.
    """
    previous = getattr(_ACTIVE_FOOTNOTE, "value", None)
    previous_entries = getattr(_ACTIVE_LEFT_OUT_ENTRIES, "value", None)
    note = (text or "").strip()
    _ACTIVE_FOOTNOTE.value = "\n".join(t for t in (previous, note) if t) or None
    entries = tuple(
        (
            str(phrase),
            None if reason is None else str(reason),
            tuple(str(label) for label in labels),
        )
        for phrase, reason, labels in left_out or ()
        if labels
    )
    _ACTIVE_LEFT_OUT_ENTRIES.value = (*(previous_entries or ()), *entries) or None
    try:
        yield
    finally:
        _ACTIVE_FOOTNOTE.value = previous
        _ACTIVE_LEFT_OUT_ENTRIES.value = previous_entries


#: Characters of the 8 pt foot caption per inch of figure width (DejaVu Sans).
_CAPTION_CHARS_PER_INCH = 15.0

#: Characters of a prose foot note per inch of figure width, for `wrap_footnote`:
#: fewer than the exclusion lines take, since a sentence's wider glyphs ran off
#: the edge at 15 (the single-cell size-over-time note's width).
_FOOTNOTE_CHARS_PER_INCH = 13.0


def wrap_footnote(fig: Any, text: str | None) -> str | None:
    """*text* broken into lines that fit *fig*'s width at the foot caption's size,
    ready for `active_footnote` (the caption does not wrap a note itself).

    Args:
        fig: The figure the note will be saved on; its width sets the line length.
        text: The note; each of its own lines is kept and wrapped on its own.
            Empty or `None` gives `None`.
    """
    import textwrap

    if not text or not text.strip():
        return None
    try:
        width_in = float(fig.get_figwidth())
    except (AttributeError, TypeError, ValueError):
        width_in = 6.4
    width = max(40, int(width_in * _FOOTNOTE_CHARS_PER_INCH))
    return "\n".join(
        textwrap.fill(line, width, break_on_hyphens=False)
        for line in text.strip().split("\n")
    )


#: The foot caption's distance from the figure's bottom edge, in points. Fixed in
#: points, not a fraction of the height: at 0.005 of a 15 in figure it rode 5 pt
#: up into the bottom row's x labels.
_CAPTION_OFFSET_PT = 2.0

#: Clear space kept between the caption's top and the lowest axes artist (tick
#: labels, x label), in points.
_CAPTION_GAP_PT = 2.0


def _exclusion_items(declared: Any, labels: Any = None) -> tuple[tuple[str, str], ...]:
    """``(("Pos02", reason), ...)`` from a ``ReplicateGate``, a
    ``{position number: reason}`` map or a ``{"Pos02": reason}`` details map."""
    excluded = getattr(declared, "excluded", declared)
    if not excluded:
        return ()
    from friendchip.runners._helpers.factors import format_position
    from friendchip.runners._helpers.scope import display_position_names

    labels = labels or getattr(declared, "labels", None)
    items = []
    for key, reason in dict(excluded).items():
        label = format_position(key) if isinstance(key, int) else str(key)
        items.append((display_position_names(label, labels), str(reason)))
    return tuple(sorted(items))


#: The chambers a split's sparse / coupled verdict took out of the level
#: statistics the figures saved inside :func:`active_exclusions` draw,
#: ``(("Pos02", "below 20 cells per frame"), ...)``.
_ACTIVE_LEFT_OUT = threading.local()


@contextlib.contextmanager
def active_exclusions(declared: Any, left_out: Any = ()):
    """Declare the positions the figures saved inside the block leave out by
    the user's declaration: each such figure carries a foot
    caption naming them, with the reason where the line has room (every reason
    is in ``details``) — a level mean drawn without Pos02 reads exactly like
    one drawn with it. Wrap the PER-LEVEL draws only: a
    per-position figure of the excluded chamber is the proof of the reason,
    and does not leave it out. ``declared``: the stage's ``ReplicateGate``,
    or a ``{position: reason}`` map; empty is a no-op.

    ``left_out``: the chambers THIS split's sparse / coupled
    verdict took out of the same level statistics, as ``(label, reason)`` pairs
    (``factors.left_out_items(verdict, gate)``) — the gate only knows the
    declaration, the verdict knows the data. Pass the verdict of the split the
    block draws, never another's; nothing left means no new text.

    Args:
        declared: The stage's `ReplicateGate`, or a `{position: reason}` map (position
            number or `"PosNN"` label); empty is a no-op.
        left_out: `(label, reason)` pairs for the chambers this split's sparse / coupled
            verdict took out, as `factors.left_out_items(verdict, gate)` returns them;
            empty adds no line.
    """
    previous = getattr(_ACTIVE_EXCLUSIONS, "value", None)
    previous_left = getattr(_ACTIVE_LEFT_OUT, "value", None)
    _ACTIVE_EXCLUSIONS.value = _exclusion_items(declared) or None
    from friendchip.runners._helpers.scope import display_position_names

    labels = getattr(declared, "labels", None)
    _ACTIVE_LEFT_OUT.value = (
        tuple(
            sorted(
                (display_position_names(str(label), labels), str(reason))
                for label, reason in (left_out or ())
            )
        )
        or None
    )
    try:
        yield
    finally:
        _ACTIVE_EXCLUSIONS.value = previous
        _ACTIVE_LEFT_OUT.value = previous_left


@contextlib.contextmanager
def active_reporter_exclusions(excluded: Any, labels: Any = None):
    """Declare the positions whose REPORTER readout the figures saved inside the
    block leave out (``acquisition.reporter_excluded_positions``): each
    such figure names them on its left-out line, with the reason where the line
    has room, after the declared exclusions. Wrap only the per-level REPORTER draws (expression,
    promoter activity, reporter peaks): a growth figure keeps those positions and
    must not say otherwise. Empty is a no-op; the previous value is restored on
    exit.

    Args:
        excluded: ``{position number: reason}`` (`reporter_exclusions`) or a
            ``{"PosNN": reason}`` details map.
        labels: ``{chamber number: shown name}`` (`chamber_labels`), so a
            chamber is named ``PosNN-kk``; `None` names every position plain.
    """
    previous = getattr(_ACTIVE_REPORTER_EXCLUSIONS, "value", None)
    _ACTIVE_REPORTER_EXCLUSIONS.value = _exclusion_items(excluded, labels) or None
    try:
        yield
    finally:
        _ACTIVE_REPORTER_EXCLUSIONS.value = previous


#: Every per-thread value a figure's text is read from, by the `FigureContext`
#: field that carries it into another process. A new ``threading.local`` in this
#: module that a draw reads belongs here and on `FigureContext`.
_CONTEXT_LOCALS: dict[str, threading.local] = {
    "axis": _ACTIVE_AXIS,
    "scope": _ACTIVE_SCOPE,
    "scope_whole": _ACTIVE_SCOPE_WHOLE,
    "exclusions": _ACTIVE_EXCLUSIONS,
    "left_out": _ACTIVE_LEFT_OUT,
    "reporter_exclusions": _ACTIVE_REPORTER_EXCLUSIONS,
    "footnote": _ACTIVE_FOOTNOTE,
    "left_out_entries": _ACTIVE_LEFT_OUT_ENTRIES,
}


def _context_env() -> dict[str, str]:
    """The environment variables a figure save reads, by `FigureContext` field."""
    return {"dpi_cap": FIGURE_DPI_CAP_ENV, "strict_notes": STRICT_FIGURE_NOTES_ENV}


#: rcParams never copied into a worker: the backend is the process's own.
_RC_NOT_CARRIED = frozenset({"backend", "backend_fallback", "interactive"})


@dataclass(frozen=True)
class FigureContext:
    """What a figure's text and resolution are read from outside its arguments,
    as the values stood on the thread that asked for the figure.

    The active axis, scope, exclusions and footnotes are per-thread state, and a
    figure drawn in another process starts with none of them: it would lose its
    foot caption and its axis check. `capture_figure_context` reads them and
    `applied_figure_context` sets them again where the figure is drawn. Every
    field is the resolved value (tuples of text, a `GroupAxis`), never the
    arguments of the block that set it, so nothing is resolved twice.
    """

    axis: Any = None
    scope: str | None = None
    scope_whole: str | None = None
    exclusions: tuple[tuple[str, str], ...] | None = None
    left_out: tuple[tuple[str, str], ...] | None = None
    reporter_exclusions: tuple[tuple[str, str], ...] | None = None
    footnote: str | None = None
    left_out_entries: tuple[tuple[str, str | None, tuple[str, ...]], ...] | None = None
    dpi_cap: str | None = None
    strict_notes: str | None = None


def capture_figure_context() -> FigureContext:
    """The calling thread's figure context, ready to pickle: the active axis,
    scope, exclusions and footnotes, and the two environment variables a save
    reads (the resolution ceiling and the strict-notes switch)."""
    return FigureContext(
        **{
            name: getattr(local, "value", None)
            for name, local in _CONTEXT_LOCALS.items()
        },
        **{name: os.environ.get(var) for name, var in _context_env().items()},
    )


def _context_values(context: FigureContext) -> dict[str, Any]:
    """Each field of *context* by name, for `applied_figure_context`. A field
    missing here is a `KeyError` at the first draw, never a caption silently
    dropped in a worker."""
    return {
        "axis": context.axis,
        "scope": context.scope,
        "scope_whole": context.scope_whole,
        "exclusions": context.exclusions,
        "left_out": context.left_out,
        "reporter_exclusions": context.reporter_exclusions,
        "footnote": context.footnote,
        "left_out_entries": context.left_out_entries,
        "dpi_cap": context.dpi_cap,
        "strict_notes": context.strict_notes,
    }


def figure_rc_params() -> dict[str, Any]:
    """This process's matplotlib rcParams, without the backend's own, for
    `applied_figure_context`: a worker starts from the defaults, the driver may
    not be on them."""
    import matplotlib

    return {k: v for k, v in matplotlib.rcParams.items() if k not in _RC_NOT_CARRIED}


@contextlib.contextmanager
def applied_figure_context(context: FigureContext, rc: Mapping[str, Any] | None = None):
    """Draw inside the block as the thread that captured *context* would have.

    Sets every per-thread value and both environment variables to the captured
    ones, including the unset ones, and puts back what was there on exit, so one
    figure's context never reaches the next.

    Args:
        context: What `capture_figure_context` returned where the figure was
            asked for.
        rc: The asking process's rcParams (`figure_rc_params`); those that differ
            here are set, and put back on exit. `None` leaves rcParams alone.
    """
    previous = {
        name: getattr(local, "value", None) for name, local in _CONTEXT_LOCALS.items()
    }
    previous_env = {var: os.environ.get(var) for var in _context_env().values()}
    previous_rc: dict[str, Any] = {}
    values = _context_values(context)
    try:
        for name, local in _CONTEXT_LOCALS.items():
            local.value = values[name]
        for name, var in _context_env().items():
            _set_env(var, values[name])
        if rc:
            import matplotlib

            # `Any`: the stubs type each rcParam's value, a copied one is opaque.
            live: Any = matplotlib.rcParams
            for key, value in rc.items():
                if key in _RC_NOT_CARRIED or key not in live:
                    continue
                current = live[key]
                if _same_rc_value(current, value):
                    continue
                previous_rc[key] = current
                live[key] = value
        yield
    finally:
        if previous_rc:
            import matplotlib

            restored: Any = matplotlib.rcParams
            for key, value in previous_rc.items():
                restored[key] = value
        for var, value in previous_env.items():
            _set_env(var, value)
        for name, local in _CONTEXT_LOCALS.items():
            local.value = previous[name]


def _set_env(var: str, value: str | None) -> None:
    """Set *var* to *value*, or unset it for `None`."""
    if value is None:
        os.environ.pop(var, None)
    else:
        os.environ[var] = value


def _same_rc_value(a: Any, b: Any) -> bool:
    """Whether two rcParams values are the same; a pair that cannot be compared
    counts as different, so it is set."""
    try:
        return bool(a == b)
    except (TypeError, ValueError):
        return False


def over_budget_notes() -> list[tuple[str, int, str]]:
    """A copy of the over-budget captions recorded in this process so far."""
    with _OVER_BUDGET_LOCK:
        return list(_OVER_BUDGET_NOTES)


def record_over_budget_notes(notes: Iterable[tuple[str, int, str]]) -> None:
    """Add the over-budget captions a worker process recorded to this process's
    list, each once, in the order given.

    Args:
        notes: ``(file name, words, caption prose)`` entries, as
            `over_budget_notes` returns them in the worker.
    """
    with _OVER_BUDGET_LOCK:
        for note in notes:
            entry = (str(note[0]), int(note[1]), str(note[2]))
            if entry not in _OVER_BUDGET_NOTES:
                _OVER_BUDGET_NOTES.append(entry)


#: The words of prose a figure's foot caption may carry: the scope line and every
#: `active_footnote` together, about two lines. The line naming the
#: chambers left out is data and counted apart: it is one line by construction.
FIGURE_NOTE_MAX_WORDS = 25

#: Set to ``1`` to make a foot caption over `FIGURE_NOTE_MAX_WORDS` raise
#: `ValueError` where it is stamped; otherwise it logs one warning per figure.
STRICT_FIGURE_NOTES_ENV = "FRIENDCHIP_STRICT_FIGURE_NOTES"

#: The logger the over-budget warning goes to: its own name, so a stage test that
#: holds `friendchip.runners` to no warnings is not failed by a note's length.
FIGURE_NOTE_LOGGER = "friendchip.figure_notes"

#: The three kinds of entry on the left-out line, in the order they are named.
_DECLARED_ENTRY = "left out (declared exclusion)"
_GATE_ENTRY = "left out of the level statistics"
_REPORTER_ENTRY = "reporter readout left out (declared)"

#: One entry of the left-out line: the kind's phrase, its reason (`None`: not
#: given), the names it lists, in order, and whether those are chambers, whose
#: consecutive numbers fold into a range (a stage's own names are shown as given).
_Entry = tuple[str, str | None, list[str], bool]


def _named(labels: list[str], ranges: bool = True) -> str:
    """*labels* as one list; chambers' consecutive numbers as a range
    (`_collapse_exclusions`) when *ranges*, else as given."""
    if not ranges:
        return ", ".join(labels)
    return ", ".join(w for w, _ in _collapse_exclusions(tuple((x, "") for x in labels)))


def _more(n: int) -> str:
    return f"; and {n} more" if n > 0 else ""


def _entry_text(
    phrase: str, reason: str | None, labels: list[str], ranges: bool = True
) -> str:
    return f"{_named(labels, ranges)} {phrase}" + (
        f": {reason}" if reason is not None else ""
    )


def _fit_entries(entries: list[_Entry], limit: int) -> tuple[str, int, bool]:
    """*entries* joined by "; " while they fit *limit* characters, the rest
    counted as "; and N more" (N names); a first entry too long on its own
    is cut with "…". Returns the line, how many names it leaves unnamed and
    whether it cut an entry."""
    total = sum(len(labels) for _, _, labels, _ in entries)
    parts: list[str] = []
    shown = 0
    for phrase, reason, labels, ranges in entries:
        fit = None
        for k in range(len(labels), 0, -1):
            entry = _entry_text(phrase, reason, labels[:k], ranges)
            if len("; ".join([*parts, entry]) + _more(total - shown - k)) <= limit:
                fit = (k, entry)
                break
        if fit is None:
            break
        parts.append(fit[1])
        shown += fit[0]
        if fit[0] < len(labels):
            break
    clipped = not parts and bool(entries)
    if clipped:
        phrase, reason, labels, ranges = entries[0]
        entry = _entry_text(phrase, reason, labels[:1], ranges)
        room = limit - len(_more(total - 1)) - 1
        parts, shown = [entry[:room].rstrip() + "…"], 1
    return "; ".join(parts) + _more(total - shown), total - shown, clipped


def _left_out_line(
    declared: Any = (),
    left_out: Any = (),
    reporter: Any = (),
    width_in: float = 6.4,
    extra: Any = (),
) -> str:
    """The ONE line naming what a figure leaves out: the
    declared exclusions, then the chambers the split's own gate left out, then
    the reporter-only exclusions, each as "<positions> left out ...: <reason>",
    then the stage's own ``extra`` entries (``(phrase, reason, labels)``, from
    `active_footnote`'s ``left_out``; one kind per phrase, its names as given),
    joined by "; " and fitted to ``width_in``. The names outlast the words
    about them: when not every name fits, each kind becomes one entry, keeping
    its reason only when it has one; then the reasons go; only then does the line
    end "; and N more" (N names), or a first entry too long even bare is cut
    with "…". Every reason is in the stage's ``details``. ``""`` when there are
    none."""
    limit = max(40, int(width_in * _CAPTION_CHARS_PER_INCH))
    kinds: list[tuple[str, list[tuple[str, str | None]], bool]] = [
        (phrase, [(str(label), str(reason)) for label, reason in items or ()], True)
        for phrase, items in (
            (_DECLARED_ENTRY, declared),
            (_GATE_ENTRY, left_out),
            (_REPORTER_ENTRY, reporter),
        )
    ]
    own: dict[str, list[tuple[str, str | None]]] = {}
    for phrase, reason, labels in extra or ():
        own.setdefault(str(phrase), []).extend(
            (str(label), None if reason is None else str(reason)) for label in labels
        )
    kinds += [(phrase, items, False) for phrase, items in own.items()]
    kinds = [kind for kind in kinds if kind[1]]
    if not kinds:
        return ""
    by_reason: list[_Entry] = []
    per_kind: list[_Entry] = []
    names_only: list[_Entry] = []
    for phrase, items, ranges in kinds:
        groups: dict[str | None, list[str]] = {}
        for label, reason in items:
            named = groups.setdefault(reason, [])
            if label not in named:
                named.append(label)
        by_reason += [
            (phrase, reason, labels, ranges) for reason, labels in groups.items()
        ]
        labels = list(dict.fromkeys(label for label, _ in items))
        per_kind.append(
            (phrase, next(iter(groups)) if len(groups) == 1 else None, labels, ranges)
        )
        names_only.append((phrase, None, labels, ranges))
    line = ""
    for entries in (by_reason, per_kind, names_only):
        line, unnamed, clipped = _fit_entries(entries, limit)
        if not unnamed and not clipped:
            break
    return line


def reporter_exclusion_caption(items: Any, width_in: float = 6.4) -> str:
    """The foot line for reporter-only exclusions ("Pos10, Pos11 reporter readout
    left out (declared): <reason>"), positions sharing a reason named together,
    on one line cut to ``width_in`` (`_left_out_line`); ``""`` when there are
    none.

    Args:
        items: ``(label, reason)`` pairs, or anything `active_reporter_exclusions`
            accepts.
        width_in: Figure width in inches the line is cut to.
    """
    items = _exclusion_items(items) if not isinstance(items, tuple) else items
    return _left_out_line(reporter=items, width_in=width_in)


def exclusion_caption(items: Any, width_in: float = 6.4, left_out: Any = ()) -> str:
    """The foot line for declared exclusions, then the chambers the data's own
    gate left out, ``left_out`` ("Pos02 left out of the level statistics: below
    20 cells per frame"): ONE line cut to ``width_in``, ending "and
    N more" past what fits (`_left_out_line`); ``""`` when there
    are none.

    Args:
        items: The declared exclusions: a tuple of `(label, reason)` pairs, or what the
            declared-exclusion reader accepts (a `ReplicateGate`, or a `{position:
            reason}` map).
        width_in: Figure width in inches the line is cut to (15 characters per
            inch, never under 40).
        left_out: `(label, reason)` pairs the split's own gate left out.
    """
    items = _exclusion_items(items) if not isinstance(items, tuple) else items
    return _left_out_line(items, left_out, (), width_in)


def _collapse_exclusions(items: tuple[tuple[str, str], ...]) -> list[tuple[str, str]]:
    """``[("Pos01, Pos03, Pos11-15", reason), ...]``: positions sharing a reason
    on one line, consecutive numbers as a range. A study label
    ``<acquisition>/PosNN`` groups per acquisition too, so two experiments'
    positions never merge into one range. A name with no trailing number is
    listed as it is."""
    from friendchip.runners._helpers import _parse_position_index

    groups: dict[tuple[str, str], list[tuple[int | None, str]]] = {}
    for label, reason in items:
        prefix, sep, name = str(label).rpartition("/")
        digits = re.search(r"\d+$", name.strip())
        num = _parse_position_index(name) if digits else None
        groups.setdefault((prefix + sep, reason), []).append((num, name))
    out = []
    for (prefix, reason), members in groups.items():
        numbered = sorted({(n, nm) for n, nm in members if n is not None})
        runs: list[list[tuple[int, str]]] = []
        for n, nm in numbered:
            if runs and n == runs[-1][-1][0] + 1:
                runs[-1].append((n, nm))
            else:
                runs.append([(n, nm)])
        words = []
        for run in runs:
            first, last = run[0][1], run[-1][1]
            if len(run) == 1:
                words.append(first)
            else:
                tail = re.search(r"\d+$", last.strip())
                words.append(f"{first}-{tail.group(0) if tail else last}")
        words += [nm for n, nm in members if n is None]
        out.append((prefix + ", ".join(words), reason))
    return out


def frame_on_values(
    ax: Any,
    framing: Any,
    shown: Any = (),
    *,
    axis: str = "y",
    pad_frac: float = 0.15,
    noun: str = "point(s)",
    note_top: bool = False,
) -> int:
    """Frame ``ax`` on the values that are measurements, and say what falls
    outside.

    One refused fit railed at its bound (ℓ_s = 100 µm beside real 4-10 µm)
    sets an autoscaled axis and squashes every real value against the floor.
    ``framing``: the values that own the scale (gated fits); ``shown``: every
    value drawn, of which those beyond the limits are COUNTED and stated on the
    axes, never dropped silently. A log axis is framed in log space. No finite
    ``framing`` value leaves the autoscale alone (the figure is all refused
    points: the caller says so). Returns the number off scale.

    Args:
        ax: The matplotlib axes whose limits are set (in place); the off-scale note is
            drawn on it.
        framing: The values that own the scale (the gated fits); non-finite values, and
            non-positive ones on a log axis, are ignored.
        shown: Every value drawn; those beyond the new limits are counted and stated on
            the axes.
        axis: `"y"` (the default) or `"x"`: which axis is framed.
        pad_frac: Margin beyond the framed range, as a fraction of its span (minimum:
            0.05 decade on a log axis, 10% of the largest value otherwise).
        noun: What the values are called in the "N <noun> off scale" note.
        note_top: Put the note in the top-right corner instead of the bottom-right.
    """
    log = (ax.get_yscale() if axis == "y" else ax.get_xscale()) == "log"
    vals = np.asarray(framing, dtype=float).ravel()
    vals = vals[np.isfinite(vals) & (vals > 0 if log else True)]
    if vals.size == 0:
        return 0
    lo, hi = float(vals.min()), float(vals.max())
    if log:
        llo, lhi = np.log10(lo), np.log10(hi)
        pad = max((lhi - llo) * pad_frac, 0.05)
        lo, hi = 10 ** (llo - pad), 10 ** (lhi + pad)
    else:
        pad = max((hi - lo) * pad_frac, abs(hi) * 0.1, 1e-9)
        lo, hi = lo - pad, hi + pad
    (ax.set_ylim if axis == "y" else ax.set_xlim)(lo, hi)
    seen = np.asarray(shown, dtype=float).ravel()
    seen = seen[np.isfinite(seen)]
    n_off = int(((seen < lo) | (seen > hi)).sum())
    if n_off:
        ax.text(
            0.98,
            0.98 if note_top else 0.02,
            f"{n_off} {noun} off scale",
            transform=ax.transAxes,
            ha="right",
            va="top" if note_top else "bottom",
            fontsize=8,
            color="#888888",
        )
    return n_off


#: Every over-budget caption stamped under strict mode in this process, as
#: ``(file name, words, caption prose)``, each once. A figure drawn best-effort
#: (inside ``except Exception``) swallows the strict raise; the test run reads this
#: list at its end and fails on what it holds.
#: Per process: a figure saved inside a spawned job is recorded in the child only.
_OVER_BUDGET_NOTES: list[tuple[str, int, str]] = []
_OVER_BUDGET_LOCK = threading.Lock()


def _check_note_budget(prose: str, path: Path | str | None) -> None:
    """Hold a foot caption's prose to `FIGURE_NOTE_MAX_WORDS`: over
    it, one warning naming the figure and its caption, or, when
    `STRICT_FIGURE_NOTES_ENV` is ``1`` (read at each call, so a test can set it),
    an entry in `_OVER_BUDGET_NOTES` and `ValueError`."""
    words = len(prose.split())
    if words <= FIGURE_NOTE_MAX_WORDS:
        return
    name = Path(path).name if isinstance(path, (str, Path)) else "a figure"
    flat = " ".join(prose.split())
    message = (
        f"figure note on {name} is {words} words (budget "
        f"{FIGURE_NOTE_MAX_WORDS}): {flat!r}"
    )
    if os.environ.get(STRICT_FIGURE_NOTES_ENV, "").strip() == "1":
        with _OVER_BUDGET_LOCK:
            if (name, words, flat) not in _OVER_BUDGET_NOTES:
                _OVER_BUDGET_NOTES.append((name, words, flat))
        raise ValueError(message)
    logging.getLogger(FIGURE_NOTE_LOGGER).warning("%s", message)


def _stamp_active_scope(fig: Any) -> None:
    """Write the active interface scope, the chambers the figure leaves out and
    the active footnote into the figure's bottom-left corner — one door, so every
    figure saved under a scope says which cells it shows, and every per-level
    figure which chambers it leaves out, whatever its title. One text, so the
    lines never overprint. The prose (scope line + footnote) is held to
    `FIGURE_NOTE_MAX_WORDS`; the left-out line is one line by construction
    (`_left_out_line`). Idempotent (a re-save does not stack captions).

    Args:
        fig: The figure about to be saved; the path `_save_figure_atomic` writes
            it to is named by the over-budget warning.
    """
    if getattr(fig, "_friendchip_scope_stamped", False):
        return
    try:
        width_in = float(fig.get_figwidth())
    except (AttributeError, TypeError, ValueError):
        width_in = 6.4
    scope_line = (
        wrap_footnote(
            fig,
            scope_caption(
                getattr(_ACTIVE_SCOPE, "value", None),
                getattr(_ACTIVE_SCOPE_WHOLE, "value", None),
            ),
        )
        or ""
    )
    footnote = getattr(_ACTIVE_FOOTNOTE, "value", None) or ""
    _check_note_budget(
        f"{scope_line}\n{footnote}", getattr(fig, "_friendchip_save_path", None)
    )
    caption = "\n".join(
        c
        for c in (
            scope_line,
            _left_out_line(
                getattr(_ACTIVE_EXCLUSIONS, "value", None) or (),
                getattr(_ACTIVE_LEFT_OUT, "value", None) or (),
                getattr(_ACTIVE_REPORTER_EXCLUSIONS, "value", None) or (),
                width_in,
                getattr(_ACTIVE_LEFT_OUT_ENTRIES, "value", None) or (),
            ),
            footnote,
        )
        if c
    )
    if not caption:
        return
    # The caption gets room at the foot, EVERY line of it, so it never prints
    # over the bottom row's x labels: the second line, and the first,
    # which sat in `tight_layout`'s pad and overlapped on a tall figure.
    # The room is ADDED below the figure, every axes keeping its size
    # in inches: shrinking the axes instead let a scope caption plus a
    # declared-exclusion reason (4 rows) push a tall y-label off the top of a
    # 6x4 in figure.
    from matplotlib.layout_engine import ConstrainedLayoutEngine

    text = fig.text(
        0.005, 0.0, caption, ha="left", va="bottom", fontsize=8, color="0.3"
    )
    extra = caption.count("\n")
    need_in = _caption_room_in(fig, text)
    engine = fig.get_layout_engine()
    h = float(fig.get_figheight())
    if isinstance(engine, ConstrainedLayoutEngine):
        # Constrained layout owns the margins, so the axes cannot be moved by
        # hand; it takes a `rect` instead, reserving the caption's whole height
        # (it fills the canvas to the bottom edge, where the caption sits).
        # Without it the caption printed over an x-axis label
        # (growth_radius_analysis' partner-effect figure, an experiment of 2026-10-22).
        dh = ((extra + 1) * 10.0 + 4.0) / 72.0 if need_in is None else need_in
        fig.set_figheight(h + dh)
        engine.set(rect=(0.0, dh / (h + dh), 1.0, 1.0 - dh / (h + dh)))
    elif engine is None or getattr(engine, "adjust_compatible", False):
        # No engine, or the placeholder `tight_layout()` leaves behind: add only
        # what the margin lacks, measured against the lowest axes artist.
        # Locator-placed axes (insets) follow their parent at draw time.
        free_in = _lowest_axes_artist_in(fig)
        if need_in is None or free_in is None:
            dh = extra * 10.0 / 72.0  # cannot measure (a stub figure): one row per line
        else:
            dh = max(0.0, need_in - free_in)
        if dh > 0:
            for ax in fig.axes:
                pos = ax.get_position(original=True)
                ax.set_position(
                    [
                        pos.x0,
                        (pos.y0 * h + dh) / (h + dh),
                        pos.width,
                        pos.height * h / (h + dh),
                    ]
                )
            fig.set_figheight(h + dh)
    text.set_y(_CAPTION_OFFSET_PT / 72.0 / float(fig.get_figheight()))
    fig._friendchip_scope_stamped = True


def _caption_room_in(fig: Any, text: Any) -> float | None:
    """Inches the foot caption *text* needs above the figure's bottom edge: its
    offset, its own height and the gap to the axes above it. None when the
    figure cannot be measured."""
    try:
        height_px = float(text.get_window_extent().height)
        dpi = float(fig.dpi)
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return None
    return (_CAPTION_OFFSET_PT + _CAPTION_GAP_PT) / 72.0 + height_px / dpi


def _lowest_axes_artist_in(fig: Any) -> float | None:
    """Height above the figure's bottom edge, in inches, of the lowest point any
    axes draws (tick labels, x label, legends): what a foot caption must stay
    under. Clamped at 0, since what falls below the edge is not drawn. None when
    the figure has no axes or cannot be measured."""
    try:
        bottoms = [
            float(box.y0) for ax in fig.axes if (box := ax.get_tightbbox()) is not None
        ]
        dpi = float(fig.dpi)
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return None
    if not bottoms:
        return None
    return max(0.0, min(bottoms) / dpi)


def _check_axis_text(*texts: str | None) -> None:
    """[INV-22] Refuse text naming Cm when the bound axis is not Cm.

    A figure that contradicts its own data is worse than a missing one, and it is
    invisible to review: the axis label is correct-looking English. Measured on
    the 2026-07-29 experiment — every growth-rate boxplot read "Chloramphenicol concentration
    (µM)" beneath four media, because the label came from a default that no call
    site contained.

    Silent when no axis is declared (the legacy/Cm case), so existing behaviour
    is unchanged and adoption is per-runner.
    """
    axis = getattr(_ACTIVE_AXIS, "value", None)
    if axis is None:
        return
    from friendchip.runners._helpers.factors import axis_label, axis_slug

    if axis_slug(axis) == "cm":
        return
    # The axis's OWN resolved label may legitimately name the drug: a sheet with
    # `Antibiotic;Antibiotic_uM` binds the dose column but names the substance in
    # the sibling, so `axis_label` returns "Cm (µM)" on an axis whose slug is
    # `antibiotic`. This guard exists to catch a HARDCODED Cm string, not the
    # axis's own answer — and when the experiment really is dosing Cm, text
    # saying so is correct by definition, whatever the column is called.
    if _CM_TEXT.search(axis_label(axis)):
        return
    for text in texts:
        if text and _CM_TEXT.search(str(text)):
            raise ValueError(
                f"[INV-22] plot text {text!r} names a Cm dose, but "
                f"this experiment is grouped by {getattr(axis, 'label', axis)!r}. "
                "Use axis_label(axis) / axis_title_suffix(axis) instead of a "
                "hardcoded Cm string."
            )


#: Characters of 13 pt title that fit in one inch of figure width — measured
#: on DejaVu Sans (matplotlib's default), where the mean glyph is ~0.55 em.
_TITLE_CHARS_PER_INCH = 10.0


def _fit_title(ax: Any, title: str) -> str:
    """Wrap ``title`` so it fits the figure it is drawn on.

    A title is set in points and a figure in inches, so a long title on a narrow figure
    runs off both edges, and nothing on the figure says so. Wrapping keeps every word. A
    title that already has newlines is wrapped line by line.

    The title is centred on the axes, not on the figure. The room it has is twice the
    distance from the axes' centre to the nearer edge of the canvas. A colourbar pulls
    the axes to the left, so the full figure width would be too much.
    """

    try:
        width_in = float(ax.figure.get_figwidth())
        box = ax.get_position()
        centre = (float(box.x0) + float(box.x1)) / 2.0
    except (AttributeError, TypeError, ValueError):
        return title
    if 0.0 < centre < 1.0:
        width_in *= 2.0 * min(centre, 1.0 - centre)
    limit = max(30, int(width_in * _TITLE_CHARS_PER_INCH))
    return "\n".join(_balanced_fill(line, limit) for line in title.split("\n"))


def _balanced_fill(line: str, limit: int) -> str:
    """Wrap ``line`` within ``limit`` into as few lines as that needs, as even
    as the words allow — so a wrap never leaves one word alone on a line."""
    import textwrap

    if len(line) <= limit or not line.strip():
        return line

    def _wrap(width: int) -> list[str]:
        return textwrap.wrap(line, width=width, break_on_hyphens=False)

    n_lines = len(_wrap(limit))
    width = -(-len(line) // n_lines)
    while width < limit and len(_wrap(width)) > n_lines:
        width += 1
    return "\n".join(_wrap(width))


#: An axis label is set in points at fontsize 11 against a title's 13, so it fits
#: more characters per inch than a title does.
_LABEL_CHARS_PER_INCH = 12.0


def _fit_axis_label(ax: Any, text: str, *, vertical: bool) -> str:
    """Wrap an axis label so it fits the edge it is drawn along.

    A y-label runs along the figure's height and an x-label along its width. A long one
    is cut at both ends, and nothing on the figure says so. The label is
    wrapped, not shrunk, because a smaller font is easily overlooked. A label that
    already has newlines is wrapped line by line.

    A label is centred on its axis, so its room is twice the distance from the axis's
    centre to the nearer edge of the canvas, as for a title (`_fit_title`).
    The axis's own length is not the limit: it would wrap short labels on every small
    panel of a multi-panel figure.
    """
    try:
        inches = float(
            ax.figure.get_figheight() if vertical else ax.figure.get_figwidth()
        )
        box = ax.get_position()
        lo, hi = (box.y0, box.y1) if vertical else (box.x0, box.x1)
        centre = (float(lo) + float(hi)) / 2.0
    except (AttributeError, TypeError, ValueError):
        return text
    if 0.0 < centre < 1.0:
        inches *= 2.0 * min(centre, 1.0 - centre)
    limit = max(24, int(inches * _LABEL_CHARS_PER_INCH))
    return "\n".join(_balanced_fill(line, limit) for line in text.split("\n"))


def _apply_plot_style(
    ax: Any,
    *,
    xlabel: str | None = None,
    ylabel: str | None = None,
    title: str | None = None,
    y_from_zero: bool | None = None,
) -> None:
    """Standard FriendChip plot style: clean spines, no grid, consistent fonts.

    ``y_from_zero`` keeps 0 in view on the y-axis, so growth rates can be compared
    across figures. A growth rate has a true zero, and an axis that starts at the
    smallest value exaggerates every difference on it.

    It is on by default when the y-label names a growth rate. Correlation coefficients,
    z-scores and effect sizes do not trigger it. Pass ``False`` to switch it off. Log
    scales are skipped, because 0 is not on them.

    The bound on the wrong side of zero, at the top or the bottom, is opened to a 5%
    margin past it. A bound that already spans zero is kept. The window only widens, so
    no observation is cut off.

    Call it after the data is plotted, so the automatic bounds are kept.
    """
    _check_axis_text(xlabel, ylabel, title)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(False)
    ax.tick_params(labelsize=9)
    if xlabel:
        ax.set_xlabel(_fit_axis_label(ax, xlabel, vertical=False), fontsize=11)
    if ylabel:
        ax.set_ylabel(_fit_axis_label(ax, ylabel, vertical=True), fontsize=11)
    if title:
        ax.set_title(_fit_title(ax, title), fontsize=13)
    if y_from_zero is None:
        y_from_zero = bool(ylabel and _GROWTH_RATE_LABEL.search(ylabel))
    if y_from_zero and ax.get_yscale() == "linear":
        lo, hi = ax.get_ylim()
        # Keep the zero line on the canvas and off the spine. A bound that does not pass
        # zero is moved past it by `_ZERO_MARGIN_FRAC` of the span. A bound already on
        # the far side of zero is not padded again. Check BOTH bounds: an entirely
        # NEGATIVE signed growth rate (`growth_rate_all_windows`) autoscales to a top
        # below 0. `or 1.0`: a window pinned to 0..0 would otherwise ask
        # matplotlib for identical limits.
        span = max(hi - lo, abs(hi), abs(lo)) or 1.0
        margin = _ZERO_MARGIN_FRAC * span
        floor = lo if lo < 0.0 else -margin
        ceiling = hi if hi > 0.0 else margin
        ax.set_ylim(bottom=floor, top=ceiling)
