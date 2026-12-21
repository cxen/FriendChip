"""``friendchip import-tiffs``: bring a folder of TIFFs into an experiment.

For a recording whose ``.lif`` / ``.nd2`` is gone. The command maps every file name
to a position, a channel and a frame (`io.tiff_set.plan_tiff_set`) and prints the
mapping; ``--dry-run`` stops there. Otherwise it writes the mapping as
``<name>.tiffset`` beside the config, sets the positions, channels, pixel size and
frame interval in the config, and runs the bio2tiff export, which reads the
``.tiffset`` as it reads a raw recording and copies the images into ``Tiff/``.

Nothing is written while the mapping has a problem, and the TIFFs in the folder are
never changed. The pixel size and the frame interval are asked for when neither the
files nor an earlier import say them: a wrong one scales every result, silently.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from friendchip.io.tiff_set import TiffSetPlan

#: Bumped when a field of ``--dry-run --json`` is renamed, removed or changes meaning.
IMPORT_JSON_SCHEMA = "friendchip.import-tiffs/1"
#: How many position x channel rows the text mapping prints; ``--json`` has them all.
ROWS_SHOWN = 40


def _channel_flags(values: list[str]) -> dict[str, str]:
    """``--channel w1=Phase`` flags as ``{raw: name}``."""
    out: dict[str, str] = {}
    for value in values:
        raw, sep, name = value.partition("=")
        if not sep or not raw.strip() or not name.strip():
            raise ValueError(
                f"--channel {value}: give it as <as in the file names>=<name>, "
                "for example --channel w1=Phase"
            )
        out[raw.strip()] = name.strip()
    return out


def _with_channel_names(
    config: Mapping[str, Any], names: Mapping[str, str]
) -> dict[str, Any]:
    """The config with these raw channels declared (`acquisition.channel_names`)."""
    from friendchip.config.store import apply_config_patch
    from friendchip.image.channels import declared_channel_names

    rows = declared_channel_names(config) | dict(names)
    return apply_config_patch(
        dict(config),
        {
            "acquisition": {
                "channel_names": [{"raw": r, "name": n} for r, n in rows.items()]
            }
        },
    )


def _foreign_tiffs(tiff_root: Path, name: str) -> str | None:
    """Why ``Tiff/`` cannot take this import: it already holds images that came from
    somewhere else, which would sit beside the imported ones in the same folders."""
    from friendchip.runners.bio2tiff import _entry_triple, read_export_record

    if next(tiff_root.glob("Pos*/*/*.[tT][iI][fF]*"), None) is None:
        return None
    record = read_export_record(tiff_root)
    if record is None:
        return (
            f"{tiff_root} already holds TIFFs that no export wrote. Move that folder "
            "out of the experiment (and give it as --from, if those are the images)"
        )
    stems = {t[0] for e in record.get("files") or [] if (t := _entry_triple(e))}
    if stems - {name}:
        return (
            f"{tiff_root} already holds the export of {', '.join(sorted(stems - {name}))}. "
            "Move it away, or import into another experiment folder"
        )
    return None


def _mapping(
    plan: TiffSetPlan, name: str, sources: Mapping[str, str]
) -> dict[str, Any]:
    """The mapping as ``--json`` prints it, and as the text is drawn from."""
    from friendchip.io.names import position_name
    from friendchip.runners._helpers import frame_runs

    rows = []
    for pos in plan.positions:
        for raw, segments in pos.files.items():
            frames = {f for f in pos.frames(raw) if f <= pos.last_frame}
            rows.append(
                {
                    "position": position_name(pos.number),
                    "position_in_names": pos.token,
                    "channel": plan.channels.get(raw),
                    "channel_in_names": raw,
                    "frames": frame_runs(frames),
                    "images": len(frames),
                    "first_file": segments[0][2],
                }
            )
    return {
        "schema": IMPORT_JSON_SCHEMA,
        "name": name,
        "folder": str(plan.folder),
        "pattern": plan.pattern,
        "files": plan.n_files,
        "frame_rule": plan.frame_note,
        "pixel_size_um": plan.pixel_size_um,
        "pixel_size_source": sources.get("pixel"),
        "interval_min": plan.interval_min,
        "interval_source": sources.get("interval"),
        "mapping": rows,
        "notes": plan.notes,
        "problems": plan.problems,
    }


def _print_mapping(mapping: Mapping[str, Any]) -> None:
    from friendchip.ui.console import print_error, print_info, print_warning

    def runs(row: Mapping[str, Any]) -> str:
        spans = [f"{a}" if a == b else f"{a}-{b}" for a, b in row["frames"]]
        return ", ".join(spans[:3]) + (" …" if len(spans) > 3 else "")

    print_info(
        f"{mapping['files']} TIFF(s) in {mapping['folder']}, read as {mapping['pattern']}"
    )
    rows = mapping["mapping"]
    table = [("Position", "Channel", "Frames", "Images", "First file")]
    for row in rows[:ROWS_SHOWN]:
        token = row["position_in_names"]
        table.append(
            (
                row["position"] + (f" ({token})" if token else ""),
                f"{row['channel'] or '?'} ({row['channel_in_names']})",
                runs(row),
                str(row["images"]),
                row["first_file"],
            )
        )
    widths = [max(len(line[i]) for line in table) for i in range(4)]
    for line in table if rows else ():
        print_info(
            "  "
            + "  ".join(
                [*(f"{c:<{w}}" for c, w in zip(line, widths, strict=False)), line[4]]
            )
        )
    if len(rows) > ROWS_SHOWN:
        print_info(
            f"  … and {len(rows) - ROWS_SHOWN} more (--dry-run --json lists them all)"
        )
    if mapping["frame_rule"]:
        print_info(f"  Frame numbers: {mapping['frame_rule']}")
    for what, unit, key in (
        ("Pixel size", "µm", "pixel_size"),
        ("Frame interval", "min", "interval"),
    ):
        value = mapping["pixel_size_um" if key == "pixel_size" else "interval_min"]
        if value:
            print_info(f"  {what}: {value:g} {unit} ({mapping[f'{key}_source']})")
    for note in mapping["notes"]:
        print_warning(f"  {note}")
    for problem in mapping["problems"]:
        print_error(f"  {problem}")


def _settle(
    flag: float | None, earlier: float | None, files: float | None
) -> tuple[float | None, str]:
    """A size or interval and where it came from: the flag, an earlier import, the files.

    A flag is taken as given, `_given_number` having refused a 0, a negative or a
    non-number. An earlier import's or the files' value that is not a number above 0
    (a file recording 0, a set imported before that refusal with ``nan``) says
    nothing, so a flag is asked for.
    """
    if flag is not None:
        return float(flag), "as given"
    for value, source in (
        (earlier, "as in the last import"),
        (files, "from the files"),
    ):
        try:
            number = float(value) if value is not None else math.nan
        except (TypeError, ValueError):
            continue
        if math.isfinite(number) and number > 0:
            return number, source
    return None, ""


def _given_number(value: float | None, flag: str) -> float | None:
    """*value* as given with *flag*, refused unless a number above 0."""
    if value is None:
        return None
    if not (math.isfinite(value) and value > 0):
        raise ImportRefused(f"{flag} must be a number above 0, not {value:g}")
    return value


class ImportRefused(Exception):
    """Why an import stopped, in the command's words.

    ``files``, ``examples`` and ``patterns`` are filled when no pattern was given:
    how many TIFFs the folder holds, some of their names, and the patterns that fit
    every one of them.
    """

    def __init__(
        self,
        message: str,
        *,
        files: int = 0,
        examples: Sequence[str] = (),
        patterns: Sequence[str] = (),
    ) -> None:
        super().__init__(message)
        self.files, self.examples, self.patterns = files, list(examples), list(patterns)


@dataclass(frozen=True)
class PlannedImport:
    """An import mapped and checked, nothing written (`plan_import`)."""

    plan: TiffSetPlan
    #: The mapping as ``--json`` prints it; its ``problems`` say why nothing may be written.
    mapping: dict[str, Any]
    #: The ``.tiffset`` file the import writes, and the folder it is written in.
    target: Path
    home: Path
    #: What that file held before this import; empty on a first one.
    earlier: Mapping[str, Any]
    #: The channel names given with this import, and whether they change the config's.
    channels: Mapping[str, str]
    renamed: bool


def plan_import(
    experiment: Path,
    config: Mapping[str, Any],
    folder: Path,
    *,
    pattern: str | None = None,
    channels: Mapping[str, str] | Sequence[str] = (),
    leave_out: Sequence[str] = (),
    name: str | None = None,
    pixel_size_um: float | None = None,
    interval_min: float | None = None,
) -> PlannedImport:
    """Map a folder of TIFFs onto an experiment and check it. Nothing is written.

    The command and the webapp's form both plan here. Raises `ImportRefused` when
    there is no mapping to show; a mapping that may not be written carries the
    reasons in ``mapping["problems"]``.

    Args:
        experiment: The experiment's folder.
        config: The experiment's config; not changed.
        folder: The folder holding the TIFFs.
        pattern: How the names are spelled; ``None`` takes the last import's.
        channels: What the channels in the names are, ``{"w1": "Phase"}``, or the
            command's ``w1=Phase`` flags.
        leave_out: Positions and channels not to import; commas separate several.
        name: What the exported files are called after; ``None`` keeps the last
            import's name, else the folder's.
        pixel_size_um: Micrometres per pixel, a number above 0; ``None`` takes the
            last import's, else the files'.
        interval_min: Minutes between two frames, a number above 0; ``None`` as for
            the pixel size.
    """
    from friendchip.config.adapters import image_source_directory
    from friendchip.image.channels import declared_channel_names
    from friendchip.io.discovery import TIFF_SET_SUFFIX, iter_microscopy_files
    from friendchip.io.tiff_set import (
        list_tiffs,
        plan_tiff_set,
        read_tiff_layout,
        read_tiff_set,
        suggest_patterns,
    )
    from friendchip.runners._helpers import _tiff_root, channel_naming_inputs

    pixel_size_um = _given_number(pixel_size_um, "--pixel-size-um")
    interval_min = _given_number(interval_min, "--interval-min")
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        raise ImportRefused(f"--from is not a folder: {folder}")
    tiff_root = _tiff_root(config, experiment)
    if experiment.is_relative_to(folder):
        raise ImportRefused(
            f"--from {folder} holds the experiment itself, whose own images would be taken "
            "for yours. Put the TIFFs in a folder of their own"
        )
    if folder.is_relative_to(tiff_root.resolve()):
        raise ImportRefused(
            f"--from is inside {tiff_root}, where the import writes. Move your TIFFs to "
            "another folder first"
        )

    # Beside the raw files, like one: the origin while working locally.
    home = Path(image_source_directory(config) or experiment).expanduser()
    present = list(iter_microscopy_files(home))
    sets = [p for p in present if p.suffix.lower() == TIFF_SET_SUFFIX]
    name = name or (sets[0].stem if len(sets) == 1 else folder.name)
    name = re.sub(r"[^\w.+-]+", "_", name).strip("_.")
    target = home / f"{name}{TIFF_SET_SUFFIX}"
    others = [p.name for p in present if p != target]
    if others:
        raise ImportRefused(
            f"{home} already holds {', '.join(others)}, which the export would read as "
            "well. Export that, or import into another experiment folder"
        )
    earlier = read_tiff_set(target) if target.exists() else {}
    pattern = pattern or earlier.get("pattern")
    if not pattern:
        names = list_tiffs(folder)
        if not names:
            raise ImportRefused(f"No .tif or .tiff file under {folder}")
        shown = list(dict.fromkeys((*names[:3], names[len(names) // 2], names[-1])))
        try:
            stacked = bool(read_tiff_layout(folder / names[0]).leading)
        except (OSError, ValueError) as exc:
            raise ImportRefused(str(exc), files=len(names), examples=shown) from exc
        fits = suggest_patterns(names, stacked=stacked)
        raise ImportRefused(
            "Say how the names are spelled with --pattern, marking {pos}, {channel} and "
            "{frame}" + (", and check it with --dry-run" if fits else ""),
            files=len(names),
            examples=shown,
            patterns=fits,
        )
    try:
        given = (
            dict(channels)
            if isinstance(channels, Mapping)
            else _channel_flags(list(channels))
        )
        named = _with_channel_names(config, given)
        plan = plan_tiff_set(
            folder,
            pattern,
            naming=channel_naming_inputs(named, experiment),
            leave_out=[p for v in leave_out for p in v.split(",") if p.strip()],
        )
    except ValueError as exc:
        raise ImportRefused(str(exc)) from exc
    sources: dict[str, str] = {}
    plan.pixel_size_um, sources["pixel"] = _settle(
        pixel_size_um, earlier.get("pixel_size_um"), plan.pixel_size_um
    )
    plan.interval_min, sources["interval"] = _settle(
        interval_min, earlier.get("interval_min"), plan.interval_min
    )
    for value, flag, what in (
        (plan.pixel_size_um, "--pixel-size-um", "pixel size"),
        (plan.interval_min, "--interval-min", "time between two frames"),
    ):
        if value is None:
            plan.problems.append(
                f"the files do not say the {what}: give {flag} (a wrong one scales every result)"
            )
    taken = _foreign_tiffs(tiff_root, name)
    if taken:
        plan.problems.append(taken)
    return PlannedImport(
        plan=plan,
        mapping=_mapping(plan, name, sources),
        target=target,
        home=home,
        earlier=earlier,
        channels=given,
        renamed=declared_channel_names(config) != declared_channel_names(named),
    )


def write_tiff_set(ready: PlannedImport) -> None:
    """Write the import's ``.tiffset``.

    Args:
        ready: A planned import whose mapping has no problem.
    """
    from friendchip.io.tiff_set import tiff_set_record
    from friendchip.runners._helpers import save_json_atomic

    save_json_atomic(ready.target, tiff_set_record(ready.plan, ready.home))


def import_config_patch(
    ready: PlannedImport, config: Mapping[str, Any]
) -> dict[str, Any]:
    """What an import changes in the config, read back from the ``.tiffset`` it wrote.

    The same images under the same names keep the ranges and channels set since.
    Raises `ImportRefused` when the file cannot be read back.

    Args:
        ready: The planned import, after `write_tiff_set`.
        config: The experiment's config; not changed.
    """
    from friendchip.io.tiff_set import read_tiff_set
    from friendchip.runners.bio2tiff import discover_bio2tiff_inputs

    named = _with_channel_names(config, ready.channels)
    patch: dict[str, Any] = {
        "growth_analysis": {
            "pixel_size_um": ready.plan.pixel_size_um,
            "time_between_images_min": ready.plan.interval_min,
        },
        "lineage_selection": {"time_between_images_min": ready.plan.interval_min},
        # The counts are copied as they are in the files.
        "acquisition": {
            "digitizer_bits": "16",
            "channel_names": named["acquisition"]["channel_names"],
        },
    }
    record = read_tiff_set(ready.target)
    fresh = ready.renamed or any(
        record[k] != ready.earlier.get(k) for k in ("channels", "positions")
    )
    scanned = (named.get("bio2tiff") or {}).get("reference_file") == ready.target.name
    if scanned and not fresh:
        return patch
    found = discover_bio2tiff_inputs(named, files=[ready.target])
    if not found.get("patch"):
        raise ImportRefused(
            f"{ready.target} cannot be read back: {'; '.join(found['errors'])}"
        )
    # The scan sets positions, channels and bio2tiff, no section of `patch` today;
    # merged key by key within a section, so one that both set keeps the scan's
    # other keys, the import's own winning.
    merged = dict(found["patch"])
    for section, keys in patch.items():
        merged[section] = {**(merged.get(section) or {}), **keys}
    return merged


def import_tiffs(args: argparse.Namespace) -> int:
    """Map a folder of TIFFs, then set the experiment up from it and export.

    Args:
        args: The parsed ``import-tiffs`` arguments: the experiment, ``folder`` and
            ``pattern`` (how the names are spelled), the mapping options, ``dry_run``,
            ``json`` and ``force``.
    """
    from friendchip.cli import main as cli
    from friendchip.config.store import (
        apply_config_patch,
        default_config,
        load_config,
        save_config,
    )
    from friendchip.ui.console import print_error, print_info, print_success

    def refuse(message: str) -> int:
        print_error(message)
        return 1

    if args.json and not args.dry_run:
        return refuse(
            "--json prints the mapping and nothing else: use it with --dry-run"
        )
    source_dir = args.source_dir.expanduser().resolve() if args.source_dir else None
    if source_dir is None and args.config is None:
        return refuse("Name the experiment: --config <folder>/friendchip_config.json")
    path = cli._config_path(args.config, source_dir)
    experiment = source_dir or path.parent
    error = cli._validate_source_dir(experiment) or cli._validate_config_write_location(
        path, experiment
    )
    if error:
        return refuse(error)
    is_new = not path.exists()
    config = default_config(experiment) if is_new else load_config(path)
    try:
        ready = plan_import(
            experiment,
            config,
            args.folder,
            pattern=args.pattern,
            channels=args.channel or [],
            leave_out=args.leave_out or [],
            name=args.name,
            pixel_size_um=args.pixel_size_um,
            interval_min=args.interval_min,
        )
    except ImportRefused as exc:
        if exc.examples:
            folder = args.folder.expanduser().resolve()
            print_info(f"{exc.files} TIFF(s) in {folder}, for example:")
        for shown in exc.examples:
            print_info(f"  {shown}")
        for fit in exc.patterns:
            print_info(f'  fits every name:  --pattern "{fit}"')
        return refuse(str(exc))

    problems = ready.mapping["problems"]
    if args.json:
        cli._write_json_text(json.dumps(ready.mapping, indent=2) + "\n")
        return 1 if problems else 0
    _print_mapping(ready.mapping)
    if problems:
        return refuse("Nothing was written.")
    if args.dry_run:
        print_info("Nothing was written. Run it again without --dry-run to import.")
        return 0

    write_tiff_set(ready)
    if is_new:
        from friendchip.config.template import initialise_experiment

        initialise_experiment(experiment, None)
        config = load_config(path)
    try:
        patch = import_config_patch(ready, config)
    except ImportRefused as exc:
        return refuse(str(exc))
    save_config(path, apply_config_patch(config, patch))
    print_success(f"Wrote {ready.target.name} and set up {path}")
    flags = ["bio2tiff", "--config", str(path), *(["--force"] if args.force else [])]
    return cli.run_stage_command(cli.build_parser().parse_args(flags))
