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
import re
from collections.abc import Mapping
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


def _with_channel_names(config: Mapping[str, Any], names: Mapping[str, str]) -> dict[str, Any]:
    """The config with these raw channels declared (`acquisition.channel_names`)."""
    from friendchip.config.store import apply_config_patch
    from friendchip.image.channels import declared_channel_names

    rows = declared_channel_names(config) | dict(names)
    return apply_config_patch(
        dict(config),
        {"acquisition": {"channel_names": [{"raw": r, "name": n} for r, n in rows.items()]}},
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


def _mapping(plan: TiffSetPlan, name: str, sources: Mapping[str, str]) -> dict[str, Any]:
    """The mapping as ``--json`` prints it, and as the text is drawn from."""
    from friendchip.io.names import position_name
    from friendchip.runners._helpers import frame_runs

    rows = []
    for pos in plan.positions:
        for raw, segments in pos.files.items():
            frames = {f for f in pos.frames(raw) if f <= pos.last_frame}
            rows.append({
                "position": position_name(pos.number),
                "position_in_names": pos.token,
                "channel": plan.channels.get(raw),
                "channel_in_names": raw,
                "frames": frame_runs(frames),
                "images": len(frames),
                "first_file": segments[0][2],
            })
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

    print_info(f"{mapping['files']} TIFF(s) in {mapping['folder']}, read as {mapping['pattern']}")
    rows = mapping["mapping"]
    table = [("Position", "Channel", "Frames", "Images", "First file")]
    for row in rows[:ROWS_SHOWN]:
        token = row["position_in_names"]
        table.append((
            row["position"] + (f" ({token})" if token else ""),
            f"{row['channel'] or '?'} ({row['channel_in_names']})",
            runs(row), str(row["images"]), row["first_file"],
        ))
    widths = [max(len(line[i]) for line in table) for i in range(4)]
    for line in table if rows else ():
        print_info("  " + "  ".join([*(f"{c:<{w}}" for c, w in zip(line, widths, strict=False)), line[4]]))
    if len(rows) > ROWS_SHOWN:
        print_info(f"  … and {len(rows) - ROWS_SHOWN} more (--dry-run --json lists them all)")
    if mapping["frame_rule"]:
        print_info(f"  Frame numbers: {mapping['frame_rule']}")
    for what, unit, key in (("Pixel size", "µm", "pixel_size"), ("Frame interval", "min", "interval")):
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
    """A size or interval and where it came from: the flag, an earlier import, the files."""
    for value, source in (
        (flag, "as given"), (earlier, "as in the last import"), (files, "from the files"),
    ):
        if value:
            return float(value), source
    return None, ""


def import_tiffs(args: argparse.Namespace) -> int:
    """Map a folder of TIFFs, then set the experiment up from it and export.

    Args:
        args: The parsed ``import-tiffs`` arguments: ``config`` or ``source_dir`` (the
            experiment), ``folder`` and ``pattern`` (how the names are spelled),
            ``channel``, ``leave_out``, ``name``, ``pixel_size_um``, ``interval_min``,
            ``dry_run``, ``json`` and ``force``.
    """
    from friendchip.cli import main as cli
    from friendchip.config.adapters import image_source_directory
    from friendchip.config.store import (
        apply_config_patch,
        default_config,
        load_config,
        save_config,
    )
    from friendchip.image.channels import declared_channel_names
    from friendchip.io.discovery import TIFF_SET_SUFFIX, iter_microscopy_files
    from friendchip.io.tiff_set import (
        list_tiffs,
        plan_tiff_set,
        read_tiff_layout,
        read_tiff_set,
        suggest_patterns,
        tiff_set_record,
    )
    from friendchip.runners._helpers import (
        _tiff_root,
        channel_naming_inputs,
        save_json_atomic,
    )
    from friendchip.ui.console import print_error, print_info, print_success

    def refuse(message: str) -> int:
        print_error(message)
        return 1

    if args.json and not args.dry_run:
        return refuse("--json prints the mapping and nothing else: use it with --dry-run")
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
    folder = args.folder.expanduser().resolve()
    if not folder.is_dir():
        return refuse(f"--from is not a folder: {folder}")
    tiff_root = _tiff_root(config, experiment)
    if experiment.is_relative_to(folder):
        return refuse(
            f"--from {folder} holds the experiment itself, whose own images would be taken "
            "for yours. Put the TIFFs in a folder of their own"
        )
    if folder.is_relative_to(tiff_root.resolve()):
        return refuse(
            f"--from is inside {tiff_root}, where the import writes. Move your TIFFs to "
            "another folder first"
        )

    # Beside the raw files, like one: the origin while working locally.
    home = Path(image_source_directory(config) or experiment).expanduser()
    present = list(iter_microscopy_files(home))
    sets = [p for p in present if p.suffix.lower() == TIFF_SET_SUFFIX]
    name = args.name or (sets[0].stem if len(sets) == 1 else folder.name)
    name = re.sub(r"[^\w.+-]+", "_", name).strip("_.")
    target = home / f"{name}{TIFF_SET_SUFFIX}"
    others = [p.name for p in present if p != target]
    if others:
        return refuse(
            f"{home} already holds {', '.join(others)}, which the export would read as "
            "well. Export that, or import into another experiment folder"
        )
    earlier = read_tiff_set(target) if target.exists() else {}
    pattern = args.pattern or earlier.get("pattern")
    if not pattern:
        names = list_tiffs(folder)
        if not names:
            return refuse(f"No .tif or .tiff file under {folder}")
        print_info(f"{len(names)} TIFF(s) in {folder}, for example:")
        for shown in dict.fromkeys((*names[:3], names[len(names) // 2], names[-1])):
            print_info(f"  {shown}")
        try:
            stacked = bool(read_tiff_layout(folder / names[0]).leading)
        except (OSError, ValueError) as exc:
            return refuse(str(exc))
        fits = suggest_patterns(names, stacked=stacked)
        for fit in fits:
            print_info(f'  fits every name:  --pattern "{fit}"')
        return refuse(
            "Say how the names are spelled with --pattern, marking {pos}, {channel} and "
            "{frame}" + (", and check it with --dry-run" if fits else "")
        )
    named_before = declared_channel_names(config)
    try:
        config = _with_channel_names(config, _channel_flags(args.channel or []))
        plan = plan_tiff_set(
            folder, pattern,
            naming=channel_naming_inputs(config, experiment),
            leave_out=[p for v in args.leave_out or [] for p in v.split(",") if p.strip()],
        )
    except ValueError as exc:
        return refuse(str(exc))
    sources: dict[str, str] = {}
    plan.pixel_size_um, sources["pixel"] = _settle(
        args.pixel_size_um, earlier.get("pixel_size_um"), plan.pixel_size_um
    )
    plan.interval_min, sources["interval"] = _settle(
        args.interval_min, earlier.get("interval_min"), plan.interval_min
    )
    for value, flag, what in (
        (plan.pixel_size_um, "--pixel-size-um", "pixel size"),
        (plan.interval_min, "--interval-min", "time between two frames"),
    ):
        if value is None:
            plan.problems.append(
                f"the files do not say the {what}: give {flag} (a wrong one scales every result)"
            )
        elif value < 0:
            plan.problems.append(f"{flag} must be above 0")
    taken = _foreign_tiffs(tiff_root, name)
    if taken:
        plan.problems.append(taken)

    mapping = _mapping(plan, name, sources)
    if args.json:
        cli._write_json_text(json.dumps(mapping, indent=2) + "\n")
        return 1 if plan.problems else 0
    _print_mapping(mapping)
    if plan.problems:
        return refuse("Nothing was written.")
    if args.dry_run:
        print_info("Nothing was written. Run it again without --dry-run to import.")
        return 0

    record = json.loads(json.dumps(tiff_set_record(plan, home)))
    fresh = any(record[k] != earlier.get(k) for k in ("channels", "positions")) or (
        named_before != declared_channel_names(config)
    )
    save_json_atomic(target, record)
    if is_new:
        from friendchip.config.template import initialise_experiment

        initialise_experiment(experiment, None)
        config = _with_channel_names(load_config(path), _channel_flags(args.channel or []))
    scanned = (config.get("bio2tiff") or {}).get("reference_file") == target.name
    patch: dict[str, Any] = {
        "growth_analysis": {
            "pixel_size_um": plan.pixel_size_um,
            "time_between_images_min": plan.interval_min,
        },
        "lineage_selection": {"time_between_images_min": plan.interval_min},
        # The counts are copied as they are in the files.
        "acquisition": {"digitizer_bits": "16"},
    }
    if fresh or not scanned:
        # The same images under the same names keep the ranges and channels set since.
        from friendchip.runners.bio2tiff import discover_bio2tiff_inputs

        found = discover_bio2tiff_inputs(config, files=[target])
        if not found.get("patch"):
            return refuse(f"{target} cannot be read back: {'; '.join(found['errors'])}")
        config = apply_config_patch(config, found["patch"])
    save_config(path, apply_config_patch(config, patch))
    print_success(f"Wrote {target.name} and set up {path}")
    flags = ["bio2tiff", "--config", str(path), *(["--force"] if args.force else [])]
    return cli.run_stage_command(cli.build_parser().parse_args(flags))
