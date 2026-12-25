from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.logging import RichHandler
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table
from rich.theme import Theme

# gruvbox-dark palette (https://github.com/morhetz/gruvbox). The whole terminal
# UI — logs, tables, and the live dashboard — draws through this one Console, so
# theming it here re-skins everything centrally. rich accepts #rrggbb, and its
# built-in Progress/BarColumn read the style *names* below (`bar.back`,
# `bar.complete`, `progress.percentage`, …), so overriding them here gives the
# progress bars distinct, consistent colours for the empty track, the fill, the
# elapsed time and the percentage without touching each column call-site.
GRUVBOX = {
    "bg1": "#3c3836",
    "bg3": "#665c54",
    "fg": "#ebdbb2",
    "gray": "#928374",
    "red": "#fb4934",
    "green": "#b8bb26",
    "yellow": "#fabd2f",
    "aqua": "#8ec07c",
    "purple": "#d3869b",
    "orange": "#fe8019",
}

_THEME = Theme(
    {
        # FriendChip semantic styles (used across CLI logs/tables).
        "friendchip.info": GRUVBOX["aqua"],
        "friendchip.success": GRUVBOX["green"],
        "friendchip.warning": GRUVBOX["yellow"],
        "friendchip.error": f"bold {GRUVBOX['red']}",
        "friendchip.stage": GRUVBOX["purple"],
        "friendchip.muted": GRUVBOX["gray"],
        # rich's built-in progress style names — distinct colour per element so
        # space / bar / time / percentage each read differently (user request).
        "bar.back": GRUVBOX["bg3"],  # empty track ("space")
        "bar.complete": GRUVBOX["aqua"],  # fill in progress
        "bar.finished": GRUVBOX["green"],  # fill at 100%
        "bar.pulse": GRUVBOX["orange"],  # indeterminate pulse
        "progress.description": GRUVBOX["fg"],
        "progress.percentage": GRUVBOX["purple"],
        "progress.elapsed": GRUVBOX["yellow"],  # time
        "progress.remaining": GRUVBOX["yellow"],
        "progress.download": GRUVBOX["orange"],  # the k/N (M-of-N) count
        "progress.spinner": GRUVBOX["aqua"],
        # rich's built-in LOG style names. Without these the dashboard rendered
        # gruvbox while every log line above it kept rich's defaults, so one run
        # showed two palettes. RichHandler draws the timestamp with `log.time`
        # (default `dim cyan`) and the level column with `logging.level.*`
        # (`blue`/`yellow`/`bold red`).
        "log.time": GRUVBOX["gray"],
        "log.path": GRUVBOX["gray"],
        "logging.keyword": f"bold {GRUVBOX['orange']}",
        "logging.level.notset": GRUVBOX["gray"],
        "logging.level.debug": GRUVBOX["gray"],
        "logging.level.info": GRUVBOX["aqua"],
        "logging.level.warning": GRUVBOX["yellow"],
        "logging.level.error": f"bold {GRUVBOX['red']}",
        "logging.level.critical": f"bold reverse {GRUVBOX['red']}",
        # The `repr.*` family is the actual source of the "neon" in log bodies:
        # RichHandler runs a ReprHighlighter over every message regardless of the
        # Console's `highlight=False`, painting numbers `bold cyan`, paths
        # `magenta`, strings `green` and booleans `bright_green/red`. Remapping
        # keeps the highlighting (it is genuinely useful on paths and counts) and
        # puts it in-palette, rather than switching it off.
        "repr.str": GRUVBOX["green"],
        "repr.number": GRUVBOX["purple"],
        "repr.number_complex": GRUVBOX["purple"],
        "repr.bool_true": f"italic {GRUVBOX['green']}",
        "repr.bool_false": f"italic {GRUVBOX['red']}",
        "repr.none": f"italic {GRUVBOX['gray']}",
        "repr.path": GRUVBOX["aqua"],
        "repr.filename": GRUVBOX["aqua"],
        "repr.url": f"underline {GRUVBOX['aqua']}",
        "repr.uuid": GRUVBOX["orange"],
        "repr.call": f"bold {GRUVBOX['purple']}",
        "repr.attrib_name": GRUVBOX["yellow"],
        "repr.attrib_value": GRUVBOX["orange"],
        "repr.tag_name": GRUVBOX["purple"],
        "repr.ellipsis": GRUVBOX["yellow"],
        "repr.error": f"bold {GRUVBOX['red']}",
        "repr.indent": GRUVBOX["gray"],
        "repr.ipv4": GRUVBOX["green"],
        "repr.ipv6": GRUVBOX["green"],
        "repr.eui48": GRUVBOX["green"],
        "repr.eui64": GRUVBOX["green"],
        # Stage banners (`─── Segmentation ───`) draw with `rule.line`, whose
        # default is `bright_green`.
        "rule.line": GRUVBOX["purple"],
        "rule.text": GRUVBOX["fg"],
        "table.title": f"italic {GRUVBOX['fg']}",
        "table.caption": f"dim italic {GRUVBOX['gray']}",
        "status.spinner": GRUVBOX["aqua"],
        # Tracebacks: `rich_tracebacks` is off for the handler, but Console
        # exception rendering still reaches these.
        "traceback.border": GRUVBOX["red"],
        "traceback.border.syntax_error": GRUVBOX["red"],
        "traceback.title": f"bold {GRUVBOX['red']}",
        "traceback.exc_type": f"bold {GRUVBOX['red']}",
        "traceback.error": f"italic {GRUVBOX['red']}",
        "traceback.offset": f"bold {GRUVBOX['red']}",
        "traceback.note": f"bold {GRUVBOX['green']}",
        "traceback.group.border": GRUVBOX["purple"],
    }
)

# Public alias so other surfaces (the live dashboard, which may render on a
# console it was handed rather than the one below) can push the same palette and
# have the friendchip.*/gruvbox style names resolve.
FRIENDCHIP_THEME = _THEME

console = Console(theme=_THEME, highlight=False, log_path=False)
error_console = Console(stderr=True, theme=_THEME, highlight=False, log_path=False)


def setup_logging(level: int = logging.INFO) -> None:
    """Install a RichHandler on the friendchip root logger (idempotent).

    Args:
        level: The ``logging`` level for both the handler and the ``friendchip``
            logger. Ignored when the logger already has a handler.
    """
    root = logging.getLogger("friendchip")
    if root.handlers:
        return
    handler = RichHandler(
        console=console,
        show_path=False,
        markup=False,
        rich_tracebacks=False,
    )
    handler.setLevel(level)
    root.setLevel(level)
    root.addHandler(handler)
    # Do not propagate to the python root logger: a dependency that calls
    # logging.basicConfig() (cellpose in the omnipose env) installs a root handler
    # and every line prints TWICE. The file log attaches to THIS logger, unaffected.
    root.propagate = False


_PROGRESS_PATTERNS = (
    "pos",
    "opening ",
    "segmenting",
    "tracking ",
    "frame ",
    "position",
)


def make_runner_callbacks(
    stage_name: str,
) -> tuple[Callable[[str], None], Progress]:
    """Return (progress_callback, Progress) for the CLI runner path.

    The callback colour-codes messages and logs them above the progress bar.
    Wrap the runner call inside ``with progress:`` to show the spinner.

    Args:
        stage_name: The stage's name, shown on the spinner and prefixed to every
            logged message.
    """
    progress = Progress(
        SpinnerColumn(),
        TextColumn("{task.description}"),
        TimeElapsedColumn(),
        console=console,
        transient=False,
    )
    task_id = progress.add_task(f"[friendchip.stage]{stage_name}[/]", total=None)

    def _callback(msg: str) -> None:
        lower = msg.lower()
        if any(pat in lower for pat in _PROGRESS_PATTERNS):
            progress.advance(task_id)
        if any(k in lower for k in ("error", "failed", "exception")):
            console.log(f"[{stage_name}]", msg, style="friendchip.error", markup=False)
        elif any(k in lower for k in ("warning", "warn", "skipping", "skipped")):
            console.log(
                f"[{stage_name}]", msg, style="friendchip.warning", markup=False
            )
        elif any(
            k in lower for k in ("finished", "completed", "done", "success", "verified")
        ):
            console.log(
                f"[{stage_name}]", msg, style="friendchip.success", markup=False
            )
        else:
            console.log(f"[{stage_name}]", msg, markup=False)

    return _callback, progress


def print_info(message: str) -> None:
    """Print a message to the console, in its colour.

    Args:
        message: The text.
    """
    console.print(message, style="friendchip.info", markup=False)


def print_success(message: str) -> None:
    """Print a success to the console, in its colour.

    Args:
        message: The text.
    """
    console.print(message, style="friendchip.success", markup=False)


def print_warning(message: str) -> None:
    """Print a warning to the console, in its colour.

    Args:
        message: The text.
    """
    console.print(message, style="friendchip.warning", markup=False)


def print_error(message: str) -> None:
    """Print an error to stderr, in its colour.

    Args:
        message: The text.
    """
    error_console.print(message, style="friendchip.error", markup=False)


def log_info(label: str, message: str) -> None:
    """Write a message to the console, with the time and a label in front.

    Args:
        label: Who is speaking, such as the stage.
        message: The text.
    """
    console.log(f"[{label}]", message, style="friendchip.info", markup=False)


def log_success(label: str, message: str) -> None:
    """Write a success to the console, with the time and a label in front.

    Args:
        label: Who is speaking, such as the stage.
        message: The text.
    """
    console.log(f"[{label}]", message, style="friendchip.success", markup=False)


def log_warning(label: str, message: str) -> None:
    """Write a warning to the console, with the time and a label in front.

    Args:
        label: Who is speaking, such as the stage.
        message: The text.
    """
    console.log(f"[{label}]", message, style="friendchip.warning", markup=False)


def log_error(label: str, message: str) -> None:
    """Write an error to stderr, with the time and a label in front.

    Args:
        label: Who is speaking, such as the stage.
        message: The text.
    """
    error_console.log(f"[{label}]", message, style="friendchip.error", markup=False)


def print_data_quality_verdict(verdict: Mapping[str, Any]) -> None:
    """Render the data_quality per-layer verdict as a rich table.

    Keeps the runner UI-agnostic: the runner returns ``verdict`` in its
    ``StageResult`` details and the CLI calls this presenter. A layer that was
    not evaluated (e.g. parity skipped in test mode, or L2b with no source
    TIFFs) shows ``—`` rather than a pass/fail mark.

    Args:
        verdict: The ``verdict`` in the stage's result details: the blocks per layer, or
            ``trustworthy`` with the ``per_split`` map and the splits and jobs without a
            result.
    """
    trust = bool(verdict.get("trustworthy", False))

    # Multi-split runs return {trustworthy, per_split} with NO layer blocks — the
    # layer detail lives in each split's own data_quality_verdict.json. Rendering
    # the layer table from that shape printed "0 cells" / "tol 0" / "✗ FAIL" for
    # layers that had actually passed, so show the per-split roll-up instead.
    per_split = verdict.get("per_split")
    if isinstance(per_split, Mapping) and "invariants" not in verdict:
        table = Table(
            title=f"Data Quality Verdict — {'TRUSTWORTHY' if trust else 'REVIEW NEEDED'}",
            title_style="friendchip.success" if trust else "friendchip.warning",
            title_justify="left",
            show_edge=True,
            header_style="friendchip.stage",
        )
        table.add_column("Split")
        table.add_column("Status", justify="center")
        for name, ok in per_split.items():
            table.add_row(
                str(name),
                "[friendchip.success]✓ pass[/]"
                if ok
                else "[friendchip.error]✗ FAIL[/]",
            )
        # A split whose every job was lost is in no `per_split` entry and the
        # verdict does not cover it, so it gets its own row.
        for name in verdict.get("splits_without_result") or []:
            table.add_row(str(name), "[friendchip.warning]no result[/]")
        # A job with no result fails its split's verdict; say why
        # the split reads FAIL when every layer that ran passed.
        lost = verdict.get("jobs_without_result") or {}
        if isinstance(lost, Mapping):
            for name, jobs in lost.items():
                if jobs:
                    table.add_row(
                        f"{name}: {len(jobs)} job(s) with no result",
                        "[friendchip.warning]REVIEW[/]",
                    )
        console.print(table)
        return

    inv = verdict.get("invariants", {})
    par = verdict.get("parity", {})
    l2b = verdict.get("parity_l2b", {})
    trk = verdict.get("tracking", {})

    def _mark(block: Mapping[str, Any], *, default_eval: bool = True) -> str:
        if not block.get("evaluated", default_eval):
            return "[friendchip.muted]—[/]"
        return (
            "[friendchip.success]✓ pass[/]"
            if block.get("pass")
            else "[friendchip.error]✗ FAIL[/]"
        )

    def _val(block: Mapping[str, Any], fmt: str, *, default_eval: bool = True) -> str:
        if not block.get("evaluated", default_eval):
            return "[friendchip.muted]not evaluated[/]"
        return fmt

    title_style = "friendchip.success" if trust else "friendchip.warning"
    verdict_word = "TRUSTWORTHY" if trust else "REVIEW NEEDED"
    table = Table(
        title=f"Data Quality Verdict — {verdict_word}",
        title_style=title_style,
        title_justify="left",
        show_edge=True,
        header_style="friendchip.stage",
    )
    table.add_column("Layer")
    table.add_column("Metric")
    table.add_column("Result", justify="right")
    table.add_column("Status", justify="center")

    table.add_row(
        "Invariants (L1)",
        f"hard-violation rate · {int(inv.get('n_cells_checked', 0)):,} cells",
        f"{inv.get('violation_rate', 0):.2e} ({int(inv.get('n_hard_violations', 0))})",
        _mark(inv),
    )
    table.add_row(
        "Parity (L2a)",
        f"max rel-diff vs tol {par.get('rel_tol', 0):g}",
        _val(par, f"{par.get('max_rel_diff', 0):.2e}"),
        _mark(par),
    )
    table.add_row(
        "Registration (L2b)",
        f"min IoU / raw-corr vs tol {l2b.get('raw_corr_tol', 0):g}",
        _val(
            l2b,
            f"{l2b.get('min_mask_iou', float('nan')):.3f} / "
            f"{l2b.get('min_raw_corr', float('nan')):.3f}",
            default_eval=False,
        ),
        _mark(l2b, default_eval=False),
    )
    table.add_row(
        "Tracking (L3)",
        f"mass-conservation median · {int(trk.get('n_suspect_tracks', 0)):,} suspect",
        f"{trk.get('mass_conservation_median', float('nan')):.3f}",
        _mark(trk),
    )
    console.print(table)


def open_file_log(source_dir: Path, stage_name: str) -> logging.FileHandler:
    """Attach a plain-text FileHandler to the friendchip root logger.

    Returns the handler so the caller can close it with close_file_log().
    File is written to <source_dir>/Logs/<iso_datetime>_<stage_name>.log.

    Args:
        source_dir: The experiment's source directory; ``Logs/`` is created
            under it.
        stage_name: The stage's name, used in the log file name.
    """
    ts = datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%SZ")
    log_dir = source_dir / "Logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{ts}_{stage_name}.log"
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setLevel(logging.DEBUG)
    fmt = logging.Formatter(
        "%(asctime)s %(name)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )
    fmt.converter = time.gmtime  # type: ignore[assignment]
    handler.setFormatter(fmt)
    root = logging.getLogger("friendchip")
    # A logger drops records below its own level BEFORE any handler sees them, so
    # the DEBUG file handler needs the logger at DEBUG; the console RichHandler
    # keeps its own INFO level. Prior level stashed on the handler, restored in close_file_log.
    setattr(handler, "_friendchip_prev_level", root.level)
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)
    return handler


def close_file_log(handler: logging.FileHandler) -> None:
    """Detach and close a FileHandler previously returned by open_file_log().

    Args:
        handler: The handler ``open_file_log`` returned; the logger level it
            raised to DEBUG is restored.
    """
    root = logging.getLogger("friendchip")
    root.removeHandler(handler)
    handler.close()
    prev_level = getattr(handler, "_friendchip_prev_level", None)
    if prev_level is not None:
        root.setLevel(prev_level)
