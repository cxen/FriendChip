"""Start an experiment's config from another experiment's config.

A campaign — the same design run on many dates — wants every config to carry
the same analysis settings and to differ ONLY in what the raw file and the
lab book say about that date. Typing the shared part into the webapp per
experiment is how the 2026 rerun's 39 configs would have drifted; reading it
from a template is how they do not.

``apply_template`` is deliberately a *subtraction*: everything in the template
transfers EXCEPT the sections that describe one particular acquisition
(:data:`EXPERIMENT_SPECIFIC_PATHS`, which also holds the export's contrast
stretch: a new experiment takes the default). The acquisition's are
re-derived from the file by ``initialise_experiment`` — the same three operations the webapp's Bio2TIFF
**Scan** and Pipeline-Settings **Detect** buttons perform, plus the frame
interval, which no button read before — or left for the user: the splits,
the condition timeline and the rectangles are lab-book and eyeball facts, and
this module cannot know them.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from friendchip.config.store import (
    DEFAULT_CONFIG_FILENAME,
    REMOVED_KEYS,
    REMOVED_NESTED_KEYS,
    SUPERSEDED_KEYS,
    apply_config_patch,
    default_config,
    load_config,
    save_config,
)

__all__ = [
    "EXPERIMENT_SPECIFIC_PATHS",
    "InitReport",
    "apply_template",
    "initialise_experiment",
    "template_patch",
]

# Dotted paths that describe ONE acquisition and never transfer between
# experiments. Anything else in the template is campaign policy and does.
EXPERIMENT_SPECIFIC_PATHS: tuple[str, ...] = (
    "schema_version",
    "last_updated",
    "friendchip_version",
    "experiment",                    # name / source_directory / notes
    "paths",                         # source / origin / working directories
    "positions",                     # what the file holds — Scan re-derives it
    "channels",                      # idem
    "bio2tiff",                      # idem (detected_* + reference_file)
    "crop_stabilisation",            # hand-picked rects
    "splits",                        # analysis windows: lab book
    "movies.timelapse_labels",       # condition timeline: lab book
    "movies.frame_range",
    "movies.lif_frame_range",
    "movies.positions",
    "movies.channels",
    "growth_analysis.pixel_size_um",  # Detect re-derives it
    "slurm.hpc_experiment_path",
    # Absolute frame cuts describing ONE acquisition, and the report only asks the user
    # to set splits/timeline/rectangles — so these travelled silently and applied
    # experiment A's windows to B while B's global splits were reset. Same
    # reason `splits` and `movies.frame_range` are above. (The per-stage frame ranges
    # once listed here are retired; `template_patch` drops every
    # REMOVED_KEYS entry.)
    "lineage_selection.analysis_end_frame",
    # The one export POLICY here, not an acquisition fact: a template written before the
    # stretch's default turned off holds `true`, and a new experiment takes
    # the shipped default instead of inheriting it (user decision).
    "acquisition.contrast_adjustment",
)


def _drop_path(tree: dict[str, Any], dotted: str) -> None:
    parts = dotted.split(".")
    node: Any = tree
    for part in parts[:-1]:
        node = node.get(part) if isinstance(node, Mapping) else None
        if node is None:
            return
    if isinstance(node, dict):
        node.pop(parts[-1], None)


def template_patch(template: Mapping[str, Any]) -> dict[str, Any]:
    """The template minus :data:`EXPERIMENT_SPECIFIC_PATHS` — what transfers.

    Retired keys, and the superseded spellings of experiment-specific keys, are
    dropped too.

    Args:
        template: Another experiment's loaded config; not mutated (a deep copy is
            pruned).
    """
    patch = deepcopy(dict(template))
    for dotted in EXPERIMENT_SPECIFIC_PATHS:
        _drop_path(patch, dotted)
    # A retired key names a behaviour that no longer exists; an older template
    # must not carry one into a new experiment.
    for section, old in REMOVED_KEYS:
        _drop_path(patch, f"{section}.{old}")
    for section, sub_key, old in REMOVED_NESTED_KEYS:
        _drop_path(patch, f"{section}.{sub_key}.{old}")
    # A superseded spelling of an experiment-specific key is experiment-specific
    # too: an older template's `movies.lif_splits` would otherwise be carried into
    # the new experiment's `timelapse_labels` on load.
    for (section, old), new in SUPERSEDED_KEYS.items():
        if f"{section}.{new}" in EXPERIMENT_SPECIFIC_PATHS:
            _drop_path(patch, f"{section}.{old}")
    return patch


def apply_template(base: Mapping[str, Any], template: Mapping[str, Any]) -> dict[str, Any]:
    """Deep-merge the transferable part of *template* onto *base*.

    Args:
        base: The config to start from (usually ``default_config`` for the new
            experiment); not mutated.
        template: Another experiment's loaded config, reduced by
            :func:`template_patch` before the merge.
    """
    return apply_config_patch(base, template_patch(template))


@dataclass
class InitReport:
    """What ``initialise_experiment`` did, for the terminal and for tests."""

    config_path: Path
    template: Path | None
    reference_file: Path | None = None
    positions: int = 0
    frame_count: int = 0
    channels: list[str] = field(default_factory=list)
    #: The file's one calibration written to the config, or None.
    pixel_size_um: float | None = None
    interval_min: float | None = None
    interval_source: str = "template"  # "file" | "template" | "default"
    gaps: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    left_to_set: list[str] = field(default_factory=list)
    #: ``raw → name (how)`` per channel, and the raw channels nobody named.
    channel_naming: list[str] = field(default_factory=list)
    unnamed_channels: list[str] = field(default_factory=list)


def initialise_experiment(
    source_dir: str | Path,
    template_path: str | Path | None,
    *,
    discover: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    pixel_sizes: Callable[[str | Path], dict[str, Any]] | None = None,
    timestamps: Callable[[str | Path], dict[str, Any]] | None = None,
) -> InitReport:
    """Create ``<source_dir>/friendchip_config.json`` from a template + the file.

    Refuses to touch an existing config: a template is a starting point, and
    silently re-applying one over hand-set values is the kind of rewrite this
    repo bans. Delete the config (or don't pass a template) to start over.

    The three probes are injectable so the logic is testable without a
    microscopy file; the defaults are the webapp's own Scan / Detect readers
    and :func:`friendchip.inspect.read_frame_timestamps`.

    Args:
        source_dir: The new experiment's directory (``~`` expanded, resolved); it
            must exist, and the config is written into it and nowhere else.
        template_path: An existing experiment's ``friendchip_config.json`` whose
            transferable keys seed the new one; ``None`` starts from the built-in
            defaults. A named template that is missing or empty is refused.
        discover: The Scan probe, config in, ``{"patch", "reference", "errors"}``
            out; ``None`` uses bio2tiff's ``discover_bio2tiff_inputs``.
        pixel_sizes: Reads per-channel pixel sizes from the reference raw file;
            ``None`` uses ``read_physical_pixel_sizes_per_channel``.
        timestamps: Reads the reference raw file's frame timestamps; ``None`` uses
            ``read_frame_timestamps``. A step in the recorded interval keeps the
            template's or default interval instead of the file's.
    """
    source = Path(source_dir).expanduser().resolve()
    config_path = source / DEFAULT_CONFIG_FILENAME
    if config_path.exists():
        raise FileExistsError(
            f"{config_path} already exists — a template only initialises a NEW "
            "config. Delete it first if you mean to start over."
        )
    if not source.is_dir():
        raise FileNotFoundError(f"Experiment source directory does not exist: {source}")

    config = default_config(source)
    template: Path | None = None
    if template_path is not None:
        template = Path(template_path).expanduser().resolve()
        # `load_config` returns {} for a path that does not exist, because an
        # ABSENT optional config is not an error. A template is the opposite: it
        # was named explicitly, so a typo or an unmounted share silently became an
        # empty patch and the new experiment was initialised from built-in
        # defaults while the report still named the missing file and `--init-only`
        # returned success.
        if not template.is_file():
            raise FileNotFoundError(f"Template config does not exist: {template}")
        template_config = load_config(template)
        if not template_config:
            raise ValueError(
                f"Template config is empty or unreadable: {template}. A template "
                f"that contributes nothing is a typo, not a starting point."
            )
        config = apply_template(config, template_config)
    report = InitReport(config_path=config_path, template=template)
    config.setdefault("experiment", {})["name"] = source.name
    if not str(config["experiment"].get("microscope") or "").strip():
        from friendchip.study import microscope_of

        config["experiment"]["microscope"] = microscope_of(source)

    # ── Scan (what the webapp's Bio2TIFF "Scan" does) ────────────────────────
    if discover is None:
        from friendchip.runners.bio2tiff import discover_bio2tiff_inputs

        discover = discover_bio2tiff_inputs
    discovery = discover(config)
    patch = discovery.get("patch")
    reference = discovery.get("reference") or {}
    if isinstance(patch, Mapping):
        config = apply_config_patch(config, patch)
        # The webapp's selection endpoint also records which groups were taken;
        # the discovery patch does not, so add it for parity with a UI-made config.
        detected = config.get("positions", {}).get("mark_and_find_groups_detected") or {}
        config.setdefault("bio2tiff", {})["selected_groups"] = list(detected)
        report.positions = len(patch.get("positions", {}).get("selected", []))
        report.frame_count = int(reference.get("frameCount") or 0)
        report.channels = list(reference.get("channels") or [])
        # How each raw channel was named, and the ones nobody named.
        report.channel_naming = list(reference.get("channelNaming") or [])
        report.unnamed_channels = [
            r for r in reference.get("rawChannels") or []
            if not any(str(n).startswith(f"{r} →") for n in report.channel_naming)
        ]
        ref_path = reference.get("path")
        report.reference_file = Path(ref_path) if ref_path else None
    for err in discovery.get("errors") or []:
        report.warnings.append(f"scan: {err}")

    # ── Detect (Pipeline Settings → pixel size) ──────────────────────────────
    if report.reference_file is not None:
        if pixel_sizes is None:
            from friendchip.inspect import read_physical_pixel_sizes_per_channel

            pixel_sizes = read_physical_pixel_sizes_per_channel
        from friendchip.inspect import detected_pixel_size_um

        detected = pixel_sizes(report.reference_file)
        size, note = detected_pixel_size_um(detected)
        if size is not None:
            # ONE value, the file's own (schema 12). The per-channel map keyed by
            # the file's raw channel names was never read: no runner asks for
            # those names, so every run took the default's first entry.
            config["growth_analysis"]["pixel_size_um"] = size
            report.pixel_size_um = size
            if note:
                report.warnings.append(f"pixel size: {note}")
        elif detected.get("error"):
            report.warnings.append(f"pixel size: {detected['error']}")

        # ── Frame interval (what no button read before) ─────────────────────
        if timestamps is None:
            from friendchip.inspect import read_frame_timestamps

            timestamps = read_frame_timestamps
        from friendchip.inspect import frame_interval_summary

        stamps = timestamps(report.reference_file)
        summary = frame_interval_summary(stamps)
        report.gaps = list(summary.get("gaps") or [])
        step = summary.get("interval_change")
        interval = summary.get("interval_min")
        if step:
            # A step in the recorded period is a TIMELAPSE BREAK (LAS X re-armed),
            # after which the file's timestamps no longer describe the acquisition
            # — the user's rule (2026-08-30): every experiment here is 5 min, and
            # no analysis window may straddle a break. So the file is NOT believed
            # for the interval; the template's / default value stands, and the
            # break is reported so the splits can be checked against it.
            report.warnings.append(
                f"timelapse BREAK: the recorded period steps from {step['before_min']:g} "
                f"to {step['after_min']:g} min at frame ~{step['frame']} — interval kept at "
                f"{config['growth_analysis'].get('time_between_images_min')} min from the "
                f"{'template' if template else 'default'}; no split may straddle frame "
                f"{step['frame']}"
            )
            interval = None
        if interval:
            config["growth_analysis"]["time_between_images_min"] = float(interval)
            config["lineage_selection"]["time_between_images_min"] = float(interval)
            report.interval_min = float(interval)
            report.interval_source = "file"
        else:
            report.interval_min = config["growth_analysis"].get("time_between_images_min")
            report.interval_source = "template" if template else "default"
            if stamps.get("error"):
                report.warnings.append(f"frame interval: {stamps['error']}")
    else:
        report.interval_min = config["growth_analysis"].get("time_between_images_min")
        report.interval_source = "template" if template else "default"

    for gap in report.gaps:
        report.warnings.append(
            f"acquisition gap: position {gap['position']} paused "
            f"{gap['minutes']} min before frame {gap['frame_after_gap']}"
        )

    report.left_to_set = [
        "splits.split_ranges (analysis windows)",
        "movies.timelapse_labels (condition timeline)",
        "crop_stabilisation.positions (Crop/Stab tab — draw or Import)",
    ]
    if report.reference_file is None:
        # No raw file answered for these: empty, or a stated value nobody
        # checked against this acquisition.
        growth = config["growth_analysis"]
        report.left_to_set[:0] = [
            "positions.selected and channels.selected (no raw file to list them from)",
            f"growth_analysis.pixel_size_um ({growth.get('pixel_size_um')} from the "
            f"{report.interval_source}, not read from a file)",
            f"growth_analysis.time_between_images_min ({report.interval_min} from the "
            f"{report.interval_source}, not read from a file)",
        ]
    if report.unnamed_channels:
        report.left_to_set.append(
            "acquisition.channel_names — name "
            + ", ".join(report.unnamed_channels)
            + " (Bio2TIFF step), or give the sample sheet's strains their fluorophore"
        )
    save_config(config_path, config)
    return report
