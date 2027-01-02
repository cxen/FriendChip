from __future__ import annotations

import argparse
import contextlib
import contextvars
import functools
import importlib
import json
import logging
import os
import sys
from collections.abc import Callable, Generator, Mapping
from pathlib import Path
from typing import Any, TextIO

from friendchip.cli.self_update import self_update_command
from friendchip.config.adapters import source_dir_path
from friendchip.config.store import (
    DEFAULT_CONFIG_FILENAME,
    GROWTH_ANALYSIS_STAGE_ORDER,
    PIPELINE_SCRIPT_NAME,
    UnreadableConfigError,
    apply_config_patch,
    config_health,
    default_config,
    load_config,
    load_stage_config,
    migrate_config,
    save_config,
    unreadable_config_refusal,
)
from friendchip.io.scopes import (
    RADIUS_BUNDLE_COLLISION_FIX,
    is_scope,
    radius_bundle_collision_note,
    table_home,
    table_scope,
)
from friendchip.notebooks import install_notebook
from friendchip.notify import (
    DEFAULT_PASSWORD_ENV,
    DEFAULT_TOKEN_ENV,
    DEFAULT_USER_ENV,
    active_backends,
    backend_enabled,
    backends_sending_without_login,
    fetch_telegram_updates,
    missing_credentials_reasons,
    notify_stage_result,
    probe_backends,
)
from friendchip.slurm import write_slurm_scripts
from friendchip.stages.base import StagePlan, StageResult, config_patch_to_save
from friendchip.stages.registry import (
    ALIASES,
    STAGES,
    SWITCHED_STAGES,
    get_stage,
    normalize_stage_name,
    plan_stage,
    run_stage,
    validate_stage,
    verify_stage,
)
from friendchip.ui.console import (
    close_file_log,
    console,
    make_runner_callbacks,
    open_file_log,
    print_data_quality_verdict,
    print_error,
    print_info,
    print_success,
    print_warning,
    setup_logging,
)
from friendchip.webapp._ssh import is_ssh_session, ssh_server_host


# Found on the lab's cluster login node.
def run_config_webapp(*args: Any, **kwargs: Any) -> Any:
    """Open the config webapp, importing the Flask server only when asked to.

    A thin wrapper rather than a top-level ``from friendchip.webapp import …``:
    `webapp.server` imports `runners._helpers` -> `imaging` -> numpy/cv2/skimage,
    and on a cluster login node whose CPU predates conda-forge numpy's x86-64-v2
    baseline `import numpy` RAISES. A module-level edge here put
    that on the import path of every CLI command, including `status`,
    `validate`, `generate-slurm` and `plan`, none of which need an array library —
    so the read-only half of the CLI could not run on the machine a person would
    naturally run it from.

    It stays a module-level NAME on purpose: `friendchip.cli.main.run_config_webapp`
    is what the CLI tests patch, and a function-level import would move the target
    and break them without changing any behaviour worth changing.

    Args:
        *args: Passed unchanged to `friendchip.webapp.run_config_webapp`; the CLI
            passes the config path first.
        **kwargs: Passed unchanged to it (the CLI passes ``source_dir``).
    """
    from friendchip.webapp import run_config_webapp as _run_config_webapp

    return _run_config_webapp(*args, **kwargs)


def _config_path(raw: str | Path | None, source_dir: Path | None = None) -> Path:
    if raw is not None:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            resolved = p.resolve()
            if not resolved.exists():
                # pixi runs tasks from the workspace root, so a path like
                # "mnt/data/..." (missing leading /) resolves to the workspace root
                # instead of "/mnt/data/...". Try the absolute interpretation first.
                abs_candidate = Path("/") / p
                if abs_candidate.exists():
                    return abs_candidate.resolve()
            return resolved
        return p.resolve()
    if source_dir is not None:
        return (source_dir / DEFAULT_CONFIG_FILENAME).resolve()
    return Path(DEFAULT_CONFIG_FILENAME).expanduser().resolve()


# Re-export the canonical adapter under the long-standing local name (D-04).
_source_dir_from_config = source_dir_path


def _validate_config_write_location(path: Path, source_dir: Path) -> str | None:
    expected = (source_dir / DEFAULT_CONFIG_FILENAME).resolve()
    if path != expected:
        return (
            "Refusing to write experiment config outside the experiment directory. "
            f"Expected config path: {expected}"
        )
    return None


def _validate_loaded_config_location(path: Path, config: dict) -> str | None:
    source_dir = _source_dir_from_config(config)
    if source_dir is None:
        return None
    expected = (source_dir / DEFAULT_CONFIG_FILENAME).resolve()
    if path != expected:
        return (
            "Refusing to use experiment config outside the experiment directory. "
            f"Expected config path: {expected}"
        )
    return None


def _validate_source_dir(source_dir: Path) -> str | None:
    if not source_dir.exists() or not source_dir.is_dir():
        return f"Experiment source directory does not exist: {source_dir}"
    return None


def _load_or_default(path: Path, source_dir: Path | None = None) -> dict:
    if path.exists():
        return load_config(path)
    return default_config(source_dir)


def _print_issues(issues_by_stage: dict[str, list[str]]) -> int:
    had_errors = False
    for stage, issues in issues_by_stage.items():
        if not issues:
            print_success(f"{stage}: OK")
            continue
        had_errors = True
        print_warning(f"{stage}:")
        for issue in issues:
            print_error(f"  - {issue}")
    return 1 if had_errors else 0


def _print_init_report(report: Any) -> None:
    print_success(f"Wrote {report.config_path}")
    if report.template is not None:
        print_info(f"  template : {report.template}")
    if report.reference_file is not None:
        print_info(
            f"  scan     : {report.reference_file.name} — {report.positions} position(s), "
            f"{report.frame_count} frame(s), channels {', '.join(report.channels) or '?'}"
        )
    for note in report.channel_naming:
        print_info(f"  channel  : {note}")
    if report.pixel_size_um is not None:
        print_info(
            f"  detect   : pixel size {report.pixel_size_um:g} µm/px (from the file)"
        )
    if report.interval_min is not None:
        print_info(
            f"  interval : {report.interval_min:g} min between frames ({report.interval_source})"
        )
    for warning in report.warnings:
        print_warning(f"  ! {warning}")
    print_info("  still to set: " + "; ".join(report.left_to_set))


def configure(args: argparse.Namespace) -> int:
    """`friendchip configure`: write the experiment's config and open the webapp on it.

    With ``--template`` or ``--init-only`` the config is first made from a template or
    the defaults; ``--init-only`` stops there.

    Args:
        args: The parsed command line.

    Returns:
        0 when the webapp closed or the config was written, 1 when it was refused.
    """
    source_dir = args.source_dir.expanduser().resolve() if args.source_dir else None
    template = getattr(args, "template", None)
    init_only = bool(getattr(args, "init_only", False))
    if template is not None or init_only:
        if source_dir is None:
            print_error("--template / --init-only need --source-dir <experiment>.")
            return 1
        from friendchip.config.template import initialise_experiment

        try:
            report = initialise_experiment(source_dir, template)
        # ValueError: a template that is empty or not JSON is refused too, with
        # its message, not a traceback.
        except (FileExistsError, FileNotFoundError, ValueError) as exc:
            print_error(str(exc))
            return 1
        _print_init_report(report)
        if init_only:
            return 0
    path = (
        _config_path(args.config, source_dir) if (args.config or source_dir) else None
    )
    config = (
        _load_or_default(path, source_dir) if path is not None else default_config()
    )
    if source_dir is None and path is not None and path.exists():
        source_dir = _source_dir_from_config(config)

    if source_dir is not None:
        source_error = _validate_source_dir(source_dir)
        if source_error:
            print_error(source_error)
            return 1
        if path is None:
            path = _config_path(None, source_dir)
        location_error = _validate_config_write_location(path, source_dir)
        if location_error:
            print_error(location_error)
            return 1
        config.setdefault("paths", {})["source_directory"] = str(source_dir)
        config.setdefault("experiment", {})["source_directory"] = str(source_dir)
        save_config(path, config)

    run_config_webapp(path, source_dir=source_dir)
    return 0


def _stale_slurm_scripts(config: dict[str, Any]) -> list[tuple[str, int | None]]:
    """This experiment's generated SLURM scripts that predate the generator.

    The scripts are written INTO the experiment directory, so an existing pair
    keeps whatever body it was generated with and nothing upgrades them. Both
    revisions so far are SILENT failures on an old script — the GPU stages die at
    import on the real partition only, and the array submissions still
    mail per task while sending no per-stage summary. Neither is
    visible from the workstation, and neither is visible in the script's output.

    `status` is where this belongs because it is the command to run first after
    a run, and "check the script's age" was previously advice
    in a bead. Never fatal: a stale script is a reason to regenerate, not a reason
    for this command to fail.
    """
    from friendchip.slurm import stale_slurm_scripts

    source = _source_dir_from_config(config)
    if source is None or not source.is_dir():
        return []
    return stale_slurm_scripts(source)


#: A stage named as an argument (`verify`, `validate --stage`, `plan --stage`):
#: an alias becomes its registered stage before the choice is checked, so every
#: door accepts what the stage commands accept and nothing more.
_STAGE_CHOICE: dict[str, Any] = {
    "type": normalize_stage_name,
    "choices": list(STAGES),
}


def _import_tiffs_command(args: argparse.Namespace) -> int:
    from friendchip.cli.import_tiffs import import_tiffs

    return _stdout_is_json(lambda a: bool(a.json))(import_tiffs)(args)


def _batch_command(args: argparse.Namespace) -> int:
    from friendchip.batch import main_batch

    return main_batch(args)


#: What `friendchip status` says, exiting 1, when no stage has any report.
STATUS_NEVER_RUN_MESSAGE = (
    "No stage has a report: nothing has run for this experiment yet."
)


def _status_verdicts(config: dict[str, Any]) -> dict[str, Any]:
    """Everything `friendchip status` concludes, computed ONCE.

    The text table and ``--json`` both render this, so they cannot disagree about
    a verdict or the exit code: a second renderer, never a second
    classifier. Reads ``.friendchip/reports/`` and a few advisory files beside the
    data (the tracking tree's split folders among them) — [INV-21] keeps that
    one-way, so nothing here decides work.
    """
    from friendchip.slurm import GENERATOR_REVISION
    from friendchip.stages.reports import (
        STATUS_MISSING,
        STATUS_NEVER_FINISHED,
        STATUS_OK,
        STATUS_RUNNING,
        STATUS_UNKNOWN,
        data_quality_status,
        declaration_status,
        distance_name_collision_status,
        montage_review_status,
        read_stage_reports,
        report_checkouts,
        report_hosts,
        reporter_background_not_rechecked,
        reporter_background_status,
        splits_from_other_code,
        stale_downstream,
        suspect_downstream,
    )

    rows = read_stage_reports(config)
    # A stage that is running right now is neither a success nor a problem, so it
    # is not counted below — asserting the fatal reading on it is exactly the
    # false alarm this command could not afford.
    benign = (STATUS_OK, STATUS_RUNNING)
    problems = [r for r in rows if r["status"] not in (*benign, STATUS_MISSING)]
    # No stage has any report: nothing to call a success, so the command exits
    # 1. The reader always returns the pipeline stages, as `not run`,
    # so an empty row list never says this.
    never_run = all(r["status"] == STATUS_MISSING for r in rows)
    return {
        "rows": rows,
        "benign": benign,
        "hosts": report_hosts(rows),
        # Which checkout wrote them. Not a problem for the exit
        # code: like `hosts`, it says where the reports came from.
        "checkouts": report_checkouts(rows),
        "stale_slurm_scripts": _stale_slurm_scripts(config),
        "generator_revision": GENERATOR_REVISION,
        # The config turns on the movies' cell-paint reads.
        "suspect": suspect_downstream(rows, config),
        "stale": stale_downstream(rows, config),
        "running": [r for r in rows if r["status"] == STATUS_RUNNING],
        "problems": problems,
        "never_finished": [
            r["stage"] for r in problems if r["status"] == STATUS_NEVER_FINISHED
        ],
        "unknown": [r for r in problems if r["status"] == STATUS_UNKNOWN],
        # The user's declared exclusions and the stages that ran under another
        # one. Not a problem for the exit code: like `stale`, it
        # says which outputs describe a previous decision.
        "declaration": declaration_status(config, rows),
        # [INV-26]: has anyone looked at the montage this data_quality drew?
        # Not a problem for the exit code: a pending look must not fail a batch.
        "montage_review": montage_review_status(config, rows),
        # data_quality's verdict: REVIEW NEEDED, and the jobs and splits with no
        # result that make it so. Not a problem for the exit code:
        # the stage ran, and like `montage_review` it asks for a look.
        "data_quality_verdict": data_quality_status(config, rows),
        # Tracking folders an older tracking spelt without a split's "+", which
        # the analyses misread. Not a problem for the exit code: like
        # `stale`, it says which outputs would be misread.
        "tracking_folders_without_sign": _tracking_folders_without_sign(config),
        # Which channels are tracked over the whole movie and which still per
        # split, while splits are declared. Not a problem for the
        # exit code: a per-split tree is read as it is; re-tracking moves it.
        "tracking_layout": _tracking_layout(config),
        # Per-split tracking folders a whole-movie tracking replaced, once its
        # lineage is built: nothing reads them, `friendchip cleanup`
        # removes them. Not a problem for the exit code: disk, not a verdict.
        "superseded_tracking_folders": _superseded_tracking_folders(config),
        # Stale split cuts of splits growth_analysis.selected_splits leaves
        # out: every stage refuses them and none cuts them again;
        # `friendchip cleanup` removes them. Not a problem for the exit code: the
        # refusing stage's own report says so.
        "left_out_stale_cuts": _left_out_stale_cuts(config),
        # Splits a stage keeps by their record whose outputs another FriendChip
        # version wrote, or a record from before records named the code, as
        # `--force` would redo. Not a problem for the exit code: the
        # outputs are what that code made.
        "splits_from_other_code": splits_from_other_code(config),
        # An image cut into chambers still holding outputs under its own
        # name: named, never deleted. Advisory, not a problem for the exit
        # code: nothing reads them once the image has chambers.
        "chambered_image_outputs": _chambered_image_outputs(config),
        # Configured distances sharing one radius bundle name, read
        # from the config so a collision is named before the radius stage
        # runs. It is not a problem for the exit code: one
        # distance simply gets no bundle until the list is changed.
        "distance_name_collisions": distance_name_collision_status(config),
        # Positions lineage found with a raised outside-chamber reporter
        # background. Not a problem for the exit code: advisory, it
        # asks for a look at those positions' reporter frames.
        "reporter_background_raised": reporter_background_status(config, rows),
        # Earlier lineage tables a narrowed run left out of that check, their
        # record naming other settings: advisory, like the above.
        "reporter_background_not_rechecked": reporter_background_not_rechecked(
            config, rows
        ),
        "never_run": never_run,
        "exit_code": 1 if problems or never_run else 0,
    }


def _chambered_image_outputs(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Each image cut into chambers that still has outputs under its own name.

    Once ``PosNN`` has chambers it is no longer analysed: its masks,
    tracks and per-position analysis files are from before the cut, and nothing
    reads them. v1 only names them. A folder matches by its exact name under each
    per-position root the stage registry declares (``Tracking/Pos04``, never
    ``Pos04-01``), and an analysis file by the ``PosNN_`` prefix; ``Tiff/PosNN`` is
    the image itself, never stale. Reads no numpy (the frontend has none).
    Returns ``[{"image", "chambers" (shown), "outputs" (relative paths, the
    analysis files counted per folder)}]``.
    """
    import os

    entries = (config.get("crop_stabilisation") or {}).get("positions") or {}
    if not any(isinstance(e, Mapping) and e.get("source") for e in entries.values()):
        return []
    from friendchip.runners._helpers.scope import (
        ANALYSIS_DIR_NAME,
        _tiff_root,
        chambered_images,
        display_position,
    )

    source = _source_dir_from_config(config)
    images = chambered_images(config)
    if not images or source is None or not source.is_dir():
        return []
    # The per-position roots, from each stage's declared layout (`.../PosNN/...`):
    # a `<...>` part is any folder there (a denoising method's).
    tiff = _tiff_root(config, source).resolve()
    roots: list[Path] = []
    for stage in STAGES.values():
        head, sep, _tail = stage.output_root.partition("PosNN/")
        if not sep:
            continue
        found = [source]
        for part in filter(None, head.split("/")):
            found = [
                q
                for p in found
                for q in (sorted(p.glob("*")) if "<" in part else [p / part])
                if q.is_dir()
            ]
        roots += [p for p in found if p.resolve() != tiff and p not in roots]
    analysis = source / ANALYSIS_DIR_NAME
    # One walk of the analysis tree for every image: (dir, file names).
    analysis_files = (
        [(here, files) for here, _dirs, files in os.walk(analysis)]
        if analysis.is_dir()
        else []
    )
    out: list[dict[str, Any]] = []
    for image, chambers in images.items():
        held = [
            (root / image).relative_to(source).as_posix()
            for root in roots
            if (root / image).is_dir()
        ]
        prefix = f"{image}_"
        for here, files in analysis_files:
            n = sum(1 for f in files if f.startswith(prefix))
            if n:
                rel = Path(here).relative_to(source).as_posix()
                held.append(f"{rel}/{prefix}* ({n} file{'s' if n != 1 else ''})")
        if held:
            out.append(
                {
                    "image": image,
                    "chambers": [display_position(config, c) for c in chambers],
                    "outputs": held,
                }
            )
    return out


def _tracking_folders_without_sign(config: Mapping[str, Any]) -> list[dict[str, str]]:
    """Split folders an older tracking spelt without the split's ``+``.

    The walk `io.splits.unsigned_split_folders`, over the
    real ``Tracking/`` tree, the selected positions and every channel folder on disk:
    while such a folder is there, lineage and the analyses leave it unread
    (``CA/`` from ``+CA`` is not a split ``ca``). Reads the config's names directly, never
    `_resolve_split_ranges`, which needs the array stack and raises on a collision;
    status is never fatal.
    """
    from friendchip.io.names import name_list
    from friendchip.io.splits import unsigned_split_folders

    source = _source_dir_from_config(config)
    tracking_root = source / "Tracking" if source is not None else None
    if tracking_root is None or not tracking_root.is_dir():
        return []
    splits = config.get("splits")
    raw = splits.get("split_ranges") if isinstance(splits, Mapping) else None
    names = [
        str(entry.get("name", "split"))
        for entry in (raw if isinstance(raw, list) else [])
        if isinstance(entry, Mapping)
    ]
    positions = config.get("positions")
    selected = positions.get("selected") if isinstance(positions, Mapping) else None
    return [
        {"where": where, "folder": old, "rename_to": new}
        for where, old, new in unsigned_split_folders(
            tracking_root, names, name_list(selected)
        )
    ]


def _tracking_layout(config: Mapping[str, Any]) -> dict[str, list[str]]:
    """Each tracked channel by layout (`io.splits.tracking_layouts`), over ``Tracking/``.

    Each entry ``PosNN/<Channel>`` (`io.splits.tracking_layouts`), over the
    selected positions, else every position on disk; both lists empty while no
    split is declared, when no channel has a layout to choose. Reads the config's
    split names directly, as `_tracking_folders_without_sign` does.
    """
    from friendchip.io.names import name_list
    from friendchip.io.splits import (
        PER_SPLIT_LAYOUT,
        WHOLE_MOVIE_LAYOUT,
        tracking_layouts,
    )

    empty: dict[str, list[str]] = {WHOLE_MOVIE_LAYOUT: [], PER_SPLIT_LAYOUT: []}
    splits = config.get("splits")
    raw = splits.get("split_ranges") if isinstance(splits, Mapping) else None
    if not isinstance(raw, list) or not any(isinstance(e, Mapping) for e in raw):
        return empty
    source = _source_dir_from_config(config)
    if source is None:
        return empty
    positions = config.get("positions")
    selected = positions.get("selected") if isinstance(positions, Mapping) else None
    return tracking_layouts(source / "Tracking", name_list(selected))


def _superseded_tracking_folders(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The per-split tracking folders `friendchip cleanup` would remove.

    `find_superseded_tracking` over the real ``Tracking/`` tree, every position on
    disk (the cleanup's own scope, so the two name the same folders), each as
    ``{folder: PosNN/<Channel>/<split>, bytes}``. Read-only; a folder the root's
    lineage has not yet replaced is not named.
    """
    from friendchip.runners._helpers.cleanup import find_superseded_tracking

    source = _source_dir_from_config(config)
    if source is None:
        return []
    tracking_root = source / "Tracking"
    found = find_superseded_tracking(tracking_root)
    return [
        {
            "folder": path.relative_to(tracking_root).as_posix(),
            "bytes": found.sizes[path],
        }
        for path in found.found
    ]


def _left_out_stale_cuts(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The stale split cuts `friendchip cleanup` would remove.

    `find_left_out_stale_cuts` over the real ``Tracking/`` tree, every position
    on disk (the cleanup's own scope, so the two name the same cuts), each as
    ``{folder: PosNN/<Channel>/lineage/splits/<split>, bytes, reason}``.
    Read-only.
    """
    from friendchip.runners._helpers.cleanup import find_left_out_stale_cuts

    source = _source_dir_from_config(config)
    if source is None:
        return []
    tracking_root = source / "Tracking"
    found = find_left_out_stale_cuts(config, tracking_root)
    return [
        {
            "folder": path.relative_to(tracking_root).as_posix(),
            "bytes": found.sizes[path],
            "reason": found.reasons[path],
        }
        for path in found.found
    ]


#: Bumped when a field of `friendchip status --json` is renamed, removed or
#: changes meaning; adding a field does not bump it.
STATUS_JSON_SCHEMA = "friendchip.status/2"

#: The per-stage fields `status --json` carries, in this order. `message` is the
#: report's own prose; every verdict is a structured field beside it.
_STATUS_JSON_ROW_FIELDS = (
    "stage",
    "status",
    "return_code",
    "checkpoint",
    "updated_at",
    # When it last ran over its outputs: its own side of `stale`; a `verify`
    # keeps the run's time.
    "ran_at",
    # When its outputs last changed: what `stale` is judged on.
    "outputs_changed_at",
    "message",
    "pid",
    "host",
    "hosts",
    "shards",
    # The checkout (Pixi manifest) and env that wrote it; "" on a report written
    # before stage reports recorded the checkout.
    "manifest",
    "pixi_env",
    "friendchip_version",
    "positions_ok",
    "positions_not_ok",
    "positions_silent",
    # A task-keyed array's tasks that never reported: named, else counted.
    "tasks_silent",
    "tasks_silent_unnamed",
)


def _status_json(path: Path, verdicts: dict[str, Any]) -> dict[str, Any]:
    """The structured rendering of `_status_verdicts` — data, no prose."""
    hosts = verdicts["hosts"]
    return {
        "schema": STATUS_JSON_SCHEMA,
        "config": str(path),
        "exit_code": verdicts["exit_code"],
        "stages": [
            {key: row.get(key) for key in _STATUS_JSON_ROW_FIELDS}
            for row in verdicts["rows"]
        ],
        "running": [r["stage"] for r in verdicts["running"]],
        "never_finished": verdicts["never_finished"],
        # Started and never wrote a result, liveness not checkable from here:
        # EITHER still running on that host OR killed. Neither is asserted.
        "unknown": [
            {"stage": r["stage"], "host": r["host"] or None}
            for r in verdicts["unknown"]
        ],
        # Reports success but READS a stage that did not complete.
        "built_on_incomplete_input": [
            {"stage": s, "reads": b} for s, b in verdicts["suspect"]
        ],
        # Reports success but last ran BEFORE a stage it reads ran again.
        "stale_generation": [{"stage": s, "reads": b} for s, b in verdicts["stale"]],
        "hosts": hosts,
        # More than one machine wrote these reports: they do not all describe
        # the same run.
        "multiple_hosts": len(hosts) > 1,
        # The checkouts that wrote these reports, each with `exists_here` on
        # this machine. More than one: not all the same code.
        "checkouts": verdicts["checkouts"],
        "multiple_checkouts": len(verdicts["checkouts"]) > 1,
        "stale_slurm_scripts": [
            {
                "script": name,
                "revision": rev,
                "generator_revision": verdicts["generator_revision"],
            }
            for name, rev in verdicts["stale_slurm_scripts"]
        ],
        # `growth_analysis.excluded_positions`: left out of every
        # level statistic, kept in every per-position output.
        "declared_exclusions": [
            {"position": p, "reason": r}
            for p, r in verdicts["declaration"]["declared"].items()
        ],
        "declaration_error": verdicts["declaration"]["error"] or None,
        # Reports success but ran under ANOTHER declaration.
        "declaration_stale": [
            {"stage": s, "ran_under": under}
            for s, under in verdicts["declaration"]["stale"]
        ],
        # Reports success but ran BEFORE the coupled replicate gate, which is
        # armed for this experiment: re-run the stage.
        "coupled_gate_stale": list(verdicts["declaration"]["coupled_stale"]),
        "details_lost": list(verdicts["declaration"].get("details_lost", [])),
        # `acquisition.reporter_excluded_positions`: a position's
        # reporter readout left out of every reporter statistic, its growth kept;
        # and the reporter-mode stages that ran under another such set.
        "reporter_exclusions": [
            {"position": p, "reason": r}
            for p, r in verdicts["declaration"].get("reporter_declared", {}).items()
        ],
        "reporter_exclusion_stale": [
            {"stage": s, "ran_under": under}
            for s, under in verdicts["declaration"].get("reporter_stale", [])
        ],
        # [INV-26] the recorded look at data_quality's montage; null when
        # data_quality has not run to success.
        "montage_review": verdicts["montage_review"],
        # data_quality's verdict once it has succeeded:
        # `trustworthy`, `complete`, the jobs and splits with no result, and
        # `predates_gate` (a verdict that reads trustworthy beside such a gap,
        # written before the gap gated it: re-run data_quality); else null.
        "data_quality_verdict": verdicts.get("data_quality_verdict"),
        # Split folders an older tracking wrote without the split's "+": no
        # analysis reads one until it is renamed.
        "tracking_folders_without_sign": verdicts.get(
            "tracking_folders_without_sign", []
        ),
        # While splits are declared, the channels tracked over the whole movie
        # and those still per split (re-track to move them); both empty else.
        "tracking_layout": verdicts.get("tracking_layout") or _tracking_layout({}),
        # Per-split tracking folders superseded by a whole-movie tracking whose
        # lineage is built: `{folder, bytes}`, which `friendchip cleanup` removes.
        "superseded_tracking_folders": verdicts.get("superseded_tracking_folders", []),
        # Stale split cuts of splits growth_analysis.selected_splits leaves out:
        # `{folder, bytes, reason}`, which every stage refuses and `friendchip
        # cleanup` removes.
        "left_out_stale_cuts": verdicts.get("left_out_stale_cuts", []),
        # Per stage, the kept split results another FriendChip version wrote or
        # whose record names none: `{stage, this_version, n, other_versions,
        # unrecorded, sample}`.
        "splits_from_other_code": verdicts.get("splits_from_other_code", []),
        # Images cut into chambers that still hold outputs under their own
        # name: from before the cut, read by nothing, never deleted.
        "chambered_image_outputs": verdicts.get("chambered_image_outputs", []),
        # Configured distances that shared one `manual_<R>um` bundle in the radius
        # stage's last successful run: the first got it, the others none.
        "distance_name_collisions": verdicts.get("distance_name_collisions", []),
        # Positions whose outside-chamber reporter background lineage found over
        # the experiment's floor by more than the typical cell signal,
        # each with `declared` when its reporter readout is already excluded.
        "reporter_background_raised": verdicts.get("reporter_background_raised", []),
        # Earlier lineage tables a run `--positions` narrowed left out of that
        # check, their record naming other settings.
        "reporter_background_not_rechecked": verdicts.get(
            "reporter_background_not_rechecked", []
        ),
    }


def _print_splits_from_other_code(entries: list[dict[str, Any]]) -> None:
    """One line per stage keeping split results another FriendChip version wrote,
    or whose record names none, with a sample.

    A reminder, not an order to re-run: only the version is compared, so the
    line names every kept result after an upgrade whether or not the stage's
    code changed. ``--force`` is worth it only when the release notes say the
    stage's outputs changed. A movie folder holds every position's movie, and a
    run renders only those of the positions it covers, so a movie stage's line
    says which ``--force`` reaches. Advisory: never the exit code.

    Args:
        entries: The ``splits_from_other_code`` verdicts, one per stage.
    """
    for entry in entries:
        stage = entry["stage"]
        movies = stage in ("growth_movies", "growth_radius_movies")
        unit = "movie(s)" if movies else "split result(s)"
        redo = (
            "re-renders those of the positions the run covers"
            if movies
            else "re-runs them"
        )
        parts = [f"{n} by {version}" for version, n in entry["other_versions"].items()]
        if entry["unrecorded"]:
            parts.append(f"{entry['unrecorded']} with no version recorded")
        more = entry["n"] - len(entry["sample"])
        sample = ", ".join(entry["sample"]) + (f" and {more} more" if more else "")
        print_info("")
        print_info(
            f"· {stage} keeps {entry['n']} {unit} made by a FriendChip version "
            f"other than {entry['this_version']} ({', '.join(parts)}). `--force` "
            f"{redo}: needed only if the release notes' Upgrading section "
            f"names this stage. Sample: {sample}."
        )


def _print_checkouts(checkouts: list[dict[str, Any]]) -> None:
    """Which FriendChip checkout wrote the reports: a note when it is
    one checkout present here, a warning when it is absent here or several."""
    if not checkouts:
        return
    if len(checkouts) == 1 and checkouts[0]["exists_here"]:
        entry = checkouts[0]
        version = ", ".join(entry["versions"]) or "unknown version"
        print_info("")
        print_info(
            f"· Written by the FriendChip checkout {entry['manifest']} ({version})."
        )
        return
    print_warning("")
    if len(checkouts) > 1:
        print_warning(
            "These reports were written by more than one FriendChip "
            "checkout, so not all by the same code:"
        )
    for entry in checkouts:
        version = ", ".join(entry["versions"]) or "unknown version"
        where = "" if entry["exists_here"] else " — NOT on this machine"
        print_warning(
            f"! {entry['manifest']} ({version}): {len(entry['stages'])} stage(s){where}"
        )
    if not all(entry["exists_here"] for entry in checkouts):
        print_warning(
            "  A checkout absent here came with a copy of the "
            "experiment; it is not one this machine can run."
        )


def _print_data_quality_verdict_status(dq: dict[str, Any] | None) -> None:
    """data_quality's verdict when it needs a look: REVIEW NEEDED,
    or a trustworthy verdict that predates the gaps gating it; and its advisory
    medium-switch, followed-cells, steady-state, shared-disturbance and
    unread-table lines whatever it says."""
    if not dq:
        return
    timeline = dq.get("timeline") or []
    if timeline:
        print_info("")
        for line in timeline:
            print_info(f"· {line}")
    lost = dq.get("jobs_without_result") or {}
    names = [
        f"{job}{'' if sp == 'root' else f' ({sp})'}"
        for sp, jobs in lost.items()
        for job in jobs
    ]
    splits = dq.get("splits_without_result") or []
    gaps: list[str] = []
    if splits:
        gaps.append(f"no result in split(s) {', '.join(splits)}")
    if names:
        head = ", ".join(names[:6]) + (
            f" and {len(names) - 6} more" if len(names) > 6 else ""
        )
        gaps.append(f"{len(names)} QC job(s) with no result: {head}")
    detail = f" ({'; '.join(gaps)})" if gaps else ""
    if dq.get("predates_gate"):
        print_info("")
        print_warning(
            "! data_quality's verdict reads TRUSTWORTHY but was written before a QC "
            f"job or split with no result failed it{detail}. Re-run data_quality."
        )
    elif dq.get("trustworthy") is False:
        print_info("")
        print_warning(
            f"! data_quality's verdict is REVIEW NEEDED{detail}; study statistics "
            "leave this acquisition out until it is TRUSTWORTHY."
        )


def _print_montage_review(review: dict[str, Any] | None, path: Path) -> None:
    """The [INV-26] line: a warning while a look is owed, a note once it is not."""
    from friendchip.io import montage_review as mr

    if review is None or review["state"] == mr.STATE_NO_MONTAGE:
        return
    print_info("")
    state = review["state"]
    when = str(review.get("reviewed_at") or "")[:10]
    hint = f"  Record the look: friendchip montage-review --config {path}"
    if state == mr.STATE_NOT_REVIEWED:
        print_warning(
            f"! data_quality's montage has not been reviewed ({review['n_strips']} "
            "strip(s)) — the experiment is not done until someone looks [INV-26]."
        )
        print_warning(hint)
    elif state == mr.STATE_STALE:
        print_warning(
            f"! The montage review ({review.get('reviewer')}, {when}) covers another "
            f"draw: data_quality re-ran since ({', '.join(review['changed'])})."
        )
        print_warning(hint)
    elif state == mr.STATE_REVIEWED:
        counts = ", ".join(f"{n} {v}" for v, n in review["counts"].items())
        print_info(
            f"· Montage reviewed by {review.get('reviewer')} on {when}: {counts}."
        )
    elif state == mr.STATE_CHECKED:
        print_info("· Montage checked (drawn before the review record existed).")


#: The stream a machine-readable command's JSON goes to: the real stdout, held
#: while everything else written to stdout is sent to stderr (`_stdout_is_json`).
_JSON_STDOUT: contextvars.ContextVar[TextIO | None] = contextvars.ContextVar(
    "friendchip_json_stdout", default=None
)


@contextlib.contextmanager
def _json_only_stdout() -> Generator[None]:
    """Keep stdout for the JSON alone while the block runs.

    Everything else written to stdout meanwhile (a log record through the rich
    handler, a `print_warning`, a stray `print`) goes to stderr: the shared rich
    console resolves `sys.stdout` at write time, so redirecting it reaches them
    all, whichever logger or helper wrote. The JSON itself is written through
    `_write_json_text`, which writes to the stdout held here.
    """
    token = _JSON_STDOUT.set(sys.stdout)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            yield
    finally:
        _JSON_STDOUT.reset(token)


def _write_json_text(text: str) -> None:
    """Write a machine-readable payload to stdout, the one held by `_json_only_stdout`."""
    stream = _JSON_STDOUT.get()
    (stream if stream is not None else sys.stdout).write(text)


def _stdout_is_json(
    when: Callable[[argparse.Namespace], bool],
) -> Callable[
    [Callable[[argparse.Namespace], int]], Callable[[argparse.Namespace], int]
]:
    """Run a command with stdout kept for its JSON whenever ``when(args)`` holds.

    The one door for every machine-readable mode (`--print-plan`, `--dry-run`,
    `plan`, `status --json`, `montage-review --json`, `describe`): `friendchip ...
    | jq` reads the whole of stdout, so a warning raised while the payload is
    built (a missing sample sheet, logged by the factors loader) made it
    unparseable. Applied to the command function, not in `main()`, so a
    caller that runs the command directly gets the same contract.
    """

    def _decorate(
        command: Callable[[argparse.Namespace], int],
    ) -> Callable[[argparse.Namespace], int]:
        @functools.wraps(command)
        def _run(args: argparse.Namespace) -> int:
            if not when(args):
                return command(args)
            with _json_only_stdout():
                return command(args)

        return _run

    return _decorate


@_stdout_is_json(
    lambda args: (
        bool(getattr(args, "json", False))
        and not getattr(args, "record", False)
        and not getattr(args, "sheet", False)
    )
)
def montage_review_command(args: argparse.Namespace) -> int:
    """List data_quality's montage strips, write the verdict sheet, or record it.

    The record is what `friendchip status` asks about ([INV-26]): a
    look is owed on every newly processed experiment, and a written rule alone
    was skipped before.

    Args:
        args: The parsed ``montage-review`` arguments. ``record`` (with ``reviewer`` and
            ``from_sheet``) wins over ``sheet``; neither lists the strips, with ``json``
            as JSON.
    """
    import getpass

    from friendchip.io import montage_review as mr

    path = _config_path(args.config)
    if not path.exists():
        print_error(f"Config not found: {path}")
        return 1
    config = load_stage_config(path)
    source = _source_dir_from_config(config)
    if source is None or not source.is_dir():
        print_error(f"source_directory is not a directory: {source}")
        return 1
    from friendchip.runners._helpers import display_position_number

    dq_dir = mr.data_quality_dir(source)

    if args.record:
        reviewer = args.reviewer or getpass.getuser()
        try:
            record = mr.record_review(source, reviewer=reviewer, sheet=args.from_sheet)
        except ValueError as exc:
            print_error(str(exc))
            return 1
        counts = ", ".join(f"{n} {v}" for v, n in record["counts"].items())
        print_success(
            f"Recorded {len(record['strips'])} verdict(s) by {record['reviewer']}: "
            f"{counts} → {dq_dir / mr.REVIEW_RECORD_NAME}"
        )
        return 0
    if args.sheet:
        try:
            sheet, n = mr.write_sheet(source, overwrite=args.overwrite)
        except (ValueError, FileExistsError) as exc:
            print_error(str(exc))
            return 1
        print_success(f"Wrote {sheet} ({n} strip(s)).")
        print_info(
            "  Fill `verdict` (" + " / ".join(mr.VERDICTS) + ") for every row, then: "
            f"friendchip montage-review --config {path} --record"
        )
        return 0

    state = mr.review_state(source)
    strips = mr.montage_strips(dq_dir)
    if args.json:
        _print_json(
            {
                **state,
                "strips": [{**s, "path": str(dq_dir / s["file"])} for s in strips],
            }
        )
        return 0
    print_info(f"Montage review: {state['state']}  ({dq_dir})")
    if strips:
        # What to do with the strips, before the list: a reviewer who has only
        # this output must be able to make each judgement (user, 2026-11-21).
        print_info("")
        for line in mr.REVIEW_GUIDE.splitlines():
            print_info(f"  {line}")
        for verdict, meaning in mr.VERDICT_MEANINGS.items():
            print_info(f"    {verdict:<9} {meaning}")
        print_info("")
    if strips:
        print_info(f"  Strips (open each; paths are under {dq_dir}):")
    for s in mr.with_hints(strips):
        print_info(
            f"  {s['split'] or '-'} {s['channel']} "
            f"{display_position_number(config, s['pos'])} "
            f"track {s['trackID']} seg {s['segment_index'] or '0'}: "
            f"growth {s['growth'] or '?'} h-1"
        )
        print_info(f"      {s['file']}")
        for hint in filter(None, s["look_for"].split("; ")):
            print_info(f"      look for: {hint}")
    if state["state"] in mr.NEEDS_LOOK:
        print_info("")
        print_info(
            f"  Next: friendchip montage-review --config {path} --sheet, open each "
            "strip, write its verdict in the sheet, then --record"
        )
    return 0


def _print_json(payload: dict[str, Any]) -> None:
    # Plain stdout, not the rich console: a parser reads this, and rich wraps
    # long lines and styles markup.
    _write_json_text(json.dumps(payload, indent=2, default=str) + "\n")


def _print_update_notice() -> None:
    """One line when a newer FriendChip release is cached for this user. Reads the cache only: the webapp and ``--version`` refresh it."""
    from friendchip import update_check

    release = update_check.available_update()
    if release is not None:
        print_info("")
        print_info(f"· {update_check.notice_line(release)}")


@_stdout_is_json(lambda args: bool(getattr(args, "json", False)))
def status(args: argparse.Namespace) -> int:
    """Print what each stage's report says happened, and flag what looks wrong.

    Reads ``.friendchip/reports/`` (and a few advisory files beside the data, such
    as tracking split folders an older tracking spelt without a ``+``) — [INV-21]
    keeps that one-way, so nothing here decides work. It exists because the
    reports already answer "did this finish?" and until now nothing asked them: a stage killed by the OOM killer
    writes no log line and leaves ``return_code: null``, which sat unnoticed for
    an hour on 2026-08-06 while four later stages ran on its missing output.

    In human mode it ends with one line when a newer FriendChip release is
    cached for this user; it reads that cache and asks nothing.

    Args:
        args: The parsed ``status`` arguments: ``config``, ``all`` (also list stages
            with no report) and ``json`` (print the ``friendchip.status/2`` document,
            with the same exit code).
    """
    code = _status_report(args)
    if not getattr(args, "json", False):
        _print_update_notice()
    return code


def _status_report(args: argparse.Namespace) -> int:
    """``status`` without the update line: every return path of the report."""
    from friendchip.io.splits import (
        PER_SPLIT_LAYOUT,
        PER_SPLIT_TRACKING_NOTE,
        RETRACK_ADVICE,
        WHOLE_MOVIE_LAYOUT,
    )
    from friendchip.stages.reports import STATUS_MISSING, STATUS_OK, STATUS_RUNNING

    as_json = bool(getattr(args, "json", False))

    def _fail(message: str) -> int:
        if as_json:
            _print_json(
                {"schema": STATUS_JSON_SCHEMA, "error": message, "exit_code": 1}
            )
        else:
            print_error(message)
        return 1

    path = _config_path(args.config)
    if not path.exists():
        return _fail(f"Config not found: {path}")
    config = load_stage_config(path)
    location_error = _validate_loaded_config_location(path, config)
    if location_error:
        return _fail(location_error)

    verdicts = _status_verdicts(config)
    rows = verdicts["rows"]
    if as_json:
        _print_json(_status_json(path, verdicts))
        return verdicts["exit_code"]

    benign = verdicts["benign"]
    width = max(len(r["stage"]) for r in rows)
    for row in rows:
        if row["status"] == STATUS_MISSING and not args.all:
            continue
        when = row["updated_at"][:19].replace("T", " ")
        mark = {STATUS_OK: "  ", STATUS_RUNNING: "· "}.get(row["status"], "! ")
        line = f"{mark}{row['stage']:<{width}}  {row['status']:<14} {when}"
        if row["message"]:
            line += f"  {row['message'][:70]}"
        (print_info if row["status"] in benign else print_warning)(line)

    # An array stage's row is folded from per-task shards; say so, because
    # "3/20 position(s) OK" and a twenty-position stage that genuinely processed
    # three are different facts and the message alone cannot separate them.
    sharded = [r for r in rows if r.get("shards")]
    if sharded:
        print_info("")
        for row in sharded:
            print_info(
                f"· {row['stage']} ran as {row['shards']} separate task(s) — the "
                "row above is folded from their reports, counted per position."
            )

    # Where the reports came from. On a cluster every report is written on a
    # compute node and read on the login node, so a foreign host is NORMAL and is
    # stated, not warned about. Reports from MORE THAN ONE machine are the real
    # signal: `.friendchip/` travels with a staged copy, so a previous machine's
    # reports sit beside this run's and read exactly like it.
    hosts = verdicts["hosts"]
    if len(hosts) > 1:
        print_warning("")
        print_warning(
            "These reports were written on more than one machine, so they do "
            "not all describe the same run:"
        )
        for entry in hosts:
            here = " (this machine)" if entry["is_this_machine"] else ""
            when = entry["newest"][:19].replace("T", " ")
            print_warning(
                f"! {entry['host']}{here}: {len(entry['stages'])} stage(s), "
                f"newest {when} — {', '.join(entry['stages'][:6])}"
            )
        print_warning(
            "  A report copied in with the experiment is not a verdict on this "
            "machine's run. Check the host before trusting a row."
        )
    elif hosts and not hosts[0]["is_this_machine"]:
        print_info("")
        print_info(
            f"· All reports were written on {hosts[0]['host']}, not here — "
            "expected when the run was on a cluster node."
        )

    _print_checkouts(verdicts["checkouts"])

    stale_scripts = verdicts["stale_slurm_scripts"]
    if stale_scripts:
        print_warning("")
        for name, revision in stale_scripts:
            seen = (
                "unstamped (predates every fix)"
                if revision is None
                else f"revision {revision}"
            )
            print_warning(
                f"! {name} is {seen}; this FriendChip generates revision "
                f"{verdicts['generator_revision']}"
            )
        print_warning(
            "  Regenerate before the next cluster run: friendchip generate-slurm "
            "--config <exp>/friendchip_config.json"
        )

    from friendchip.runners._helpers import chamber_labels, display_position_names

    labels = chamber_labels(config)
    declaration = verdicts["declaration"]
    if declaration["error"]:
        print_warning("")
        print_warning(
            # The error names its key: growth_analysis.excluded_positions or
            # acquisition.reporter_excluded_positions.
            f"! A declared exclusion cannot be read: "
            f"{declaration['error']} — every analysis stage refuses it."
        )
    if declaration["declared"]:
        print_info("")
        for position, reason in declaration["declared"].items():
            print_info(
                f"· {display_position_names(position, labels)} is declared excluded — left out of every level "
                f"statistic, its per-position outputs kept: {reason}"
            )
    if declaration["stale"]:
        print_warning("")
        for stage, ran_under in declaration["stale"]:
            under = ", ".join(ran_under) or "no exclusion"
            print_warning(
                f"! {stage} ran under another declaration ({under}) — its level "
                "statistics do not reflect the current one. Re-run it."
            )
    if declaration.get("reporter_declared"):
        print_info("")
        for position, reason in declaration["reporter_declared"].items():
            print_info(
                f"· {display_position_names(position, labels)}'s reporter readout is declared excluded — left out "
                f"of every reporter statistic, its growth kept: {reason}"
            )
    if declaration.get("reporter_stale"):
        print_warning("")
        for stage, ran_under in declaration["reporter_stale"]:
            under = ", ".join(ran_under) or "no reporter exclusion"
            print_warning(
                f"! {stage} ran under another reporter exclusion ({under}) — its "
                "reporter statistics do not reflect the current one. Re-run it."
            )
    if declaration["coupled_stale"]:
        # The coupled partner gate.
        print_warning("")
        print_warning(
            "! In a declared dose split, a prototroph + auxotroph pair with either "
            "strain below growth_analysis.min_cells_per_frame leaves every level "
            "statistic. These stages ran before that rule. "
            "Re-run them: " + ", ".join(declaration["coupled_stale"])
        )
    if declaration.get("details_lost"):
        print_warning("")
        print_warning(
            "! These stages' reports hold only a failed verification, so the "
            "exclusions and gates of their run cannot be read. Re-run them: "
            + ", ".join(declaration["details_lost"])
        )
    if verdicts["suspect"]:
        print_warning("")
        for stage, blocker in verdicts["suspect"]:
            print_warning(
                f"! {stage} reports success but READS {blocker}, which did not "
                "complete — its output may be built on missing input"
            )
        # Once per input, however many stages read it: the reports say only that
        # its run did not complete, a verify what it left.
        for blocker in dict.fromkeys(up for _stage, up in verdicts["suspect"]):
            print_warning(
                f"  Check what {blocker} left on disk: friendchip verify {blocker} "
                f"--config {path}"
            )
    if verdicts["stale"]:
        print_warning("")
        for stage, blocker in verdicts["stale"]:
            print_warning(
                f"! {stage} last ran BEFORE {blocker}, which it reads, ran again "
                "— its output describes the previous generation. Re-run it if "
                "you are about to read it."
            )
    for entry in verdicts.get("chambered_image_outputs", []):
        print_warning(
            f"! {entry['image']} is cut into chambers "
            f"({', '.join(entry['chambers'])}) but still holds outputs from "
            f"before the cut, which nothing reads: {'; '.join(entry['outputs'])}. "
            "Delete them by hand."
        )
    unsigned = verdicts.get("tracking_folders_without_sign", [])
    if unsigned:
        print_warning("")
        print_warning(
            f"! {len(unsigned)} tracking split folder(s) lost a '+' from the "
            "split name in an older version, and are not read. Rename each to its "
            f"split, or delete it and {RETRACK_ADVICE}:"
        )
        for entry in unsigned:
            print_warning(
                f"  Tracking/{entry['where']}: {entry['folder']!r} -> "
                f"{entry['rename_to']!r}"
            )
    layout = verdicts.get("tracking_layout") or {}
    whole = layout.get(WHOLE_MOVIE_LAYOUT, [])
    per_split = layout.get(PER_SPLIT_LAYOUT, [])
    if whole or per_split:
        print_info("")
        parts = (
            [
                f"whole movie at {len(whole)} channel(s), each split cut out of "
                "it by growth_analysis"
            ]
            if whole
            else []
        )
        parts += [f"per split at {len(per_split)} channel(s)"] if per_split else []
        print_info(f"· Tracking layout: {'; '.join(parts)}")
    if per_split:
        print_warning(
            f"! {len(per_split)} channel(s) still {PER_SPLIT_TRACKING_NOTE} "
            "(the analyses read them as they are): " + ", ".join(per_split)
        )
    superseded = verdicts.get("superseded_tracking_folders", [])
    if superseded:
        shown = 5
        names = ", ".join(entry["folder"] for entry in superseded[:shown])
        more = f" and {len(superseded) - shown} more" if len(superseded) > shown else ""
        size = sum(entry["bytes"] for entry in superseded) / 2**30
        print_info("")
        print_info(
            f"· {len(superseded)} per-split tracking folder(s), {size:.1f} GiB, are "
            "replaced by the whole-movie tracking and are not read: "
            f"{names}{more}. `friendchip cleanup --config "
            f"{path}` lists them; --apply removes them."
        )
    left_out_cuts = verdicts.get("left_out_stale_cuts", [])
    if left_out_cuts:
        shown = 5
        names = ", ".join(entry["folder"] for entry in left_out_cuts[:shown])
        more = (
            f" and {len(left_out_cuts) - shown} more"
            if len(left_out_cuts) > shown
            else ""
        )
        print_warning("")
        print_warning(
            f"! {len(left_out_cuts)} stale split cut(s) of split(s) that "
            "growth_analysis.selected_splits leaves out: "
            f"{names}{more}. Every stage that reads them refuses. "
            f"`friendchip cleanup --config {path}` lists them; --apply "
            "removes them."
        )
    _print_splits_from_other_code(verdicts.get("splits_from_other_code", []))
    collision_note = radius_bundle_collision_note(
        {
            entry["bundle"]: [entry["measured_um"], *entry["unmeasured_um"]]
            for entry in verdicts.get("distance_name_collisions", [])
        }
    )
    if collision_note:
        print_warning("")
        print_warning(
            f"! {collision_note} {RADIUS_BUNDLE_COLLISION_FIX} Then re-run "
            "growth_radius_analysis."
        )
    for entry in verdicts.get("reporter_background_raised", []):
        line = (
            f"{entry['position']} {entry['reporter']}: outside-chamber background "
            f"{entry['outside_background']:.0f} is {entry['excess']:.0f} over the "
            f"experiment's floor {entry['floor']:.0f}, more than the typical cell "
            f"signal {entry['typical_signal']:.0f} (lineage)"
        )
        if entry.get("declared"):
            print_info("")
            print_info(f"· {line}; its reporter readout is declared excluded.")
        else:
            print_warning("")
            print_warning(
                f"! {line} — a glow over that field? Look at its reporter frames, "
                "and declare it in acquisition.reporter_excluded_positions if so."
            )
    for entry in verdicts.get("reporter_background_not_rechecked", []):
        print_warning("")
        print_warning(
            f"! {entry['table']}: reporter background not re-checked: its table "
            f"was built under other settings ({entry['reason']}) (lineage). "
            "Re-run lineage on that position to compare it again."
        )
    _print_data_quality_verdict_status(verdicts.get("data_quality_verdict"))
    _print_montage_review(verdicts["montage_review"], path)
    running = verdicts["running"]
    if running:
        print_info("")
        for row in running:
            pid = f" (pid {row['pid']})" if row["pid"] else ""
            print_info(f"· {row['stage']} is running right now{pid} — not a problem.")
    if verdicts["never_run"]:
        print_error(STATUS_NEVER_RUN_MESSAGE)
        return verdicts["exit_code"]
    if not verdicts["problems"]:
        print_info("")
        print_info(
            "Every stage that has finished reports success."
            if running
            else "Every stage that has run reports success."
        )
        return 0
    never = verdicts["never_finished"]
    if never:
        print_warning("")
        print_warning(
            f"Never finished (killed or crashed, so no log line was written): "
            f"{', '.join(never)}"
        )
    if verdicts["unknown"]:
        # Both readings, named. The record says the stage started and never wrote a
        # result; this machine cannot check the writing process, so it is EITHER
        # still running over there OR it was killed. Asserting either would be a lie.
        print_warning("")
        for row in verdicts["unknown"]:
            where = f" on {row['host']}" if row["host"] else ""
            print_warning(
                f"! {row['stage']} started{where} and never wrote a result — it is "
                "either still running there or was killed; liveness cannot be "
                "checked from this machine"
            )
    return verdicts["exit_code"]


@_stdout_is_json(lambda args: True)
def completion_command(args: argparse.Namespace) -> int:
    """Print the completion script for ``args.shell``, generated from this parser.

    Args:
        args: The parsed ``completion`` arguments; ``shell`` is ``zsh`` or ``bash``.
    """
    from friendchip.cli.completion import completion_script

    # The script alone on stdout, so `> file` and `source <(...)` read it clean.
    _write_json_text(completion_script(args.shell, build_parser()))
    return 0


@_stdout_is_json(lambda args: True)
def describe_command(args: argparse.Namespace) -> int:
    """The tool's own description, derived from its registries.

    JSON only for now: its readers are agents, and a prose rendering would be a
    second thing to keep in step with the first. Without ``--json`` it still
    prints JSON rather than guess at a human layout.

    Args:
        args: The parsed ``describe`` arguments; none is read, since the output is
            JSON whether or not ``--json`` was given.
    """
    from friendchip.cli.describe import describe

    _print_json(describe(build_parser()))
    return 0


def validate(args: argparse.Namespace) -> int:
    """`friendchip validate`: name what stops a stage from running, without running it.

    It also reports how far the config is behind the installed version and what the
    sample sheet leaves unclear.

    Args:
        args: The parsed command line.

    Returns:
        0 when nothing stops the stages asked about, non-zero otherwise.
    """
    path = _config_path(args.config)
    if not path.exists():
        print_error(f"Config not found: {path}")
        return 1
    config = load_config(path)
    location_error = _validate_loaded_config_location(path, config)
    if location_error:
        print_error(location_error)
        return 1
    _print_config_health(config, path)
    stages = [args.stage] if args.stage else list(STAGES)
    issues = {
        stage: [issue.message for issue in validate_stage(config, stage)]
        for stage in stages
    }
    rc = _print_issues(issues)
    if _print_identity_issues(config):
        rc = 1
    if "growth_analysis" in stages:
        _print_frame_interval_warnings(config)
    return rc


def _print_identity_issues(config: dict[str, Any]) -> bool:
    """Name every position the sample sheet declares but cannot bind.

    An error, not advisory: such a position gets no identity, so its channels
    are coloured and labelled by fluorophore and its role is unknown to every
    analysis. Silent when the sheet binds every position or declares nothing.
    """
    from friendchip.runners._helpers import display_position_number, unbound_identity

    src = _source_dir_from_config(config)
    if src is None:
        return False
    try:
        unbound = unbound_identity(src, config)
    except (OSError, ValueError) as exc:
        print_warning(f"sample sheet: could not read it ({exc})")
        return False
    if not unbound:
        return False
    print_warning("sample sheet (cell identity):")
    for pos, reason in sorted(unbound.items()):
        print_error(f"  - {display_position_number(config, pos)}: {reason}")
    return True


def _print_frame_interval_warnings(config: dict[str, Any]) -> None:
    """The irregular-interval guard. Advisory — never changes the exit code.

    Reads ``Tiff/_frame_times.json`` and, without one, only whether a raw file is
    there; it never opens one, so ``validate`` stays cheap. Silent when every
    analysis window is regular.
    """
    from friendchip.config.adapters import image_source_directory
    from friendchip.io.discovery import iter_microscopy_files
    from friendchip.io.frame_times import (
        FRAME_TIMES_NAME,
        irregular_interval_warnings,
        read_frame_times,
    )
    from friendchip.runners._helpers import (
        _resolve_split_ranges,
        _tiff_root,
        frame_interval_min,
    )

    src = _source_dir_from_config(config)
    if src is None:
        return
    record = read_frame_times(_tiff_root(config, src))
    if record is None:
        if not any(iter_microscopy_files(image_source_directory(config) or src)):
            # TIFFs placed by hand: nothing to read the times from.
            print_warning(
                f"growth_analysis: no Tiff/{FRAME_TIMES_NAME} and no raw file to read "
                "the frame times from: growth is timed on the constant "
                "growth_analysis.time_between_images_min"
            )
            return
        print_warning(
            f"growth_analysis: no Tiff/{FRAME_TIMES_NAME} yet — the next growth_analysis "
            "run backfills it from the raw files (bio2tiff writes it on export)"
        )
        return
    try:
        windows = {name: (lo, hi) for name, lo, hi in _resolve_split_ranges(config)}
    except ValueError:
        return
    try:
        nominal = frame_interval_min(config)
    except ValueError as exc:  # every stage timed on it refuses it too
        print_warning(f"growth_analysis: {exc}")
        return
    for line in irregular_interval_warnings(record, windows, nominal):
        print_warning(f"growth_analysis: {line}")


def _warn_stale_config_for_stage(
    config: dict[str, Any], path: Path, stage_name: str
) -> None:
    """One advisory line when *this* stage's own config is behind. Never fatal.

    Scoped deliberately to the sections the stage reads — its own section plus
    ``compute`` — rather than every missing key. An unscoped warning fires on all
    eight stages of a ``run_pipeline.sh`` run, which trains people to ignore it;
    scoped, it is normally silent and means "a value this stage uses is coming
    from a built-in default, not your config". The full picture is in
    ``friendchip validate``.
    """
    try:
        health = config_health(config, None)
        relevant = [
            key
            for key in health["missing_keys"]
            if key == stage_name
            or key.startswith((f"{stage_name}.", "compute.", "compute"))
        ]
        if not relevant:
            return
        written = health["written_version"] or "an older version"
        print_warning(
            f"Config predates FriendChip {health['installed_version']} "
            f"(written by {written}). Missing from sections this stage reads: "
            f"{', '.join(relevant[:4])}"
            f"{', …' if len(relevant) > 4 else ''} — using built-in defaults. "
            f"Fix: friendchip migrate --config {path}"
        )
    except Exception:  # noqa: BLE001 - diagnostic: advisory only, never break a run
        return


def _print_config_health(config: dict[str, Any], path: Path) -> None:
    """Report config/script staleness. Advisory — never changes the exit code.

    Silent when the config is current, so a healthy experiment prints nothing.
    """
    health = config_health(config, path)
    missing = health["missing_keys"]
    stages_missing = health["script_missing_stages"]
    script = health["script"]
    if not missing and script in ("current", "unknown") and not stages_missing:
        return
    print_warning("Config health:")
    written = (
        health["written_version"] or f"unknown (pre-{health['installed_version']})"
    )
    print_info(
        f"  written by     : {written}  (installed {health['installed_version']})"
    )
    if missing:
        shown = ", ".join(missing[:6]) + (", …" if len(missing) > 6 else "")
        print_info(f"  missing keys   : {len(missing)}  ({shown})")
    label = {
        "missing": "absent",
        "stale": "stale — FriendChip wrote it, but it predates current stages",
        "user_owned": "hand-edited or pre-provenance (left alone by default)",
        "current": "up to date",
    }.get(script, script)
    detail = f" — would not run: {', '.join(stages_missing)}" if stages_missing else ""
    print_info(f"  {PIPELINE_SCRIPT_NAME}: {label}{detail}")
    print_info(f"  → fix: friendchip migrate --config {path}")


def _dotted(config: Mapping[str, Any], key: str) -> Any:
    """``config["a"]["b"]...`` for ``"a.b..."``, or None where the path breaks."""
    node: Any = config
    for part in key.split("."):
        node = node.get(part) if isinstance(node, Mapping) else None
    return node


def migrate(args: argparse.Namespace) -> int:
    """Fill in config keys added since the experiment was set up + refresh the
    pipeline script. Idempotent; safe to re-run.

    Args:
        args: The parsed ``migrate`` arguments; only ``config`` is read, at its own
            ``source_directory``. The old file is kept as ``.json.old`` when a value
            changes.
    """
    path = _config_path(args.config)
    if not path.exists():
        print_error(f"Config not found: {path}")
        return 1
    config = load_config(path)
    location_error = _validate_loaded_config_location(path, config)
    if location_error:
        print_error(location_error)
        return 1
    try:
        added, removed, rewritten, script, prior = migrate_config(path)
    except (OSError, ValueError, RuntimeError) as exc:
        print_error(f"Migration failed: {exc}")
        return 1
    if added:
        print_info(f"Added {len(added)} missing config key(s):")
        for key in added:
            print_info(f"  + {key}")
    if removed:
        # A renamed key the runners already ignore: `missing_keys` cannot see it,
        # so without this line a cleanup would be invisible to the user.
        print_info(f"Dropped {len(removed)} superseded (renamed) config key(s):")
        for key in removed:
            print_info(f"  - {key}")
    if rewritten:
        # What changes is that the file — and the webapp control reading it — now
        # SAYS what runs. Printed from the two files, not assumed: this line used to
        # print `"" -> "auto"` for every rewrite, the role row's, whatever was
        # rewritten (`compute.backend`, `movies.colour_preset`).
        after = load_config(path)
        print_info(f"Spelled out {len(rewritten)} legacy value(s):")
        for key in rewritten:
            print_info(
                f"  ~ {key}: {json.dumps(_dotted(config, key))} -> "
                f"{json.dumps(_dotted(after, key))}"
            )
    if added or removed or rewritten:
        print_info(f"  previous config kept as {path.name}.old")
    else:
        print_info("Config already has every current key.")
    if script is None:
        print_info(f"{PIPELINE_SCRIPT_NAME} is already up to date.")
    elif prior == "missing":
        print_info(f"Created {script.name}.")
    elif prior == "user_owned":
        print_warning(
            f"Replaced {script.name} — it was hand-edited (or predates provenance "
            f"tracking). Previous version kept as {script.name}.old; "
            f"`diff {script.name}.old {script.name}` shows what changed, including "
            f"any optional stages you had enabled."
        )
    else:
        print_info(f"Refreshed {script.name} (it predated current stages).")
    return 0


RE_ANALYSE_HINT = "friendchip reanalyse --config <config>"


def _resume_payload(plan: StagePlan) -> dict[str, Any]:
    """The ``resume`` block of one stage's plan entry.

    ``supported`` says the stage resumes; ``counted`` adds the numbers.
    ``counted: true``: skip/redo/unknown are the runner's own resume decision over the
    jobs it would dispatch, never a re-derivation. ``counted: false`` with a ``note``:
    the runner could not answer (wrong env, no inputs); absent: no ``preview_resume``.

    """
    payload: dict[str, Any] = {
        "supported": plan.resumes_work,
        "note": (
            "completed jobs are skipped — from a record that is "
            "VALIDATED, never trusted on presence alone"
            if plan.resumes_work
            else "no resume record — every job recomputes on a re-run"
        ),
    }
    preview = plan.resume_preview
    if preview is None:
        return payload
    if preview.note:
        payload["counted"] = False
        payload["count_note"] = preview.note
        return payload
    payload["counted"] = True
    payload["skip"] = preview.skip
    payload["redo"] = preview.redo
    payload["unknown"] = preview.unknown
    payload["jobs"] = preview.total
    if preview.reasons:
        payload["redo_because"] = list(preview.reasons)
    if preview.caveats:
        # Qualifies the count, never replaces it — see ResumePreview.caveats.
        payload["caveats"] = list(preview.caveats)
    return payload


@_stdout_is_json(lambda args: True)
def print_plan(args: argparse.Namespace) -> int:
    """`friendchip plan`: print, as JSON, what each stage would check and run, and what a
    re-run would skip.

    The summary for a person goes to stderr. Nothing is run or written.

    Args:
        args: The parsed command line.
    """
    path = _config_path(args.config)
    if not path.exists():
        print_error(f"Config not found: {path}")
        return 1
    config = load_stage_config(path)
    location_error = _validate_loaded_config_location(path, config)
    if location_error:
        print_error(location_error)
        return 1
    if getattr(args, "force", False):
        # Same runtime-only copy the stage commands make: the preview then asks the
        # resume decision the forced run would make, so plan and run cannot disagree.
        from friendchip.runners._helpers import FORCE_KEY

        config = {**config, FORCE_KEY: True}
    stages = [args.stage] if args.stage else list(STAGES)
    payload = []
    payload_plans: list[StagePlan] = []
    resumable: list[str] = []
    redo: list[str] = []
    # `plan`'s STDOUT is the machine-readable JSON contract; everything human goes to
    # stderr. `preview_resume` logs through the shared rich console, which resolves
    # `sys.stdout` at write time; `_stdout_is_json` on this command sends it there.
    count = not getattr(args, "no_count", False)
    for stage_name in stages:
        payload_plans.append(
            plan_stage(
                config,
                stage_name,
                count=count,
                count_expensive=bool(getattr(args, "count_all", False)),
            )
        )
    for plan in payload_plans:
        (resumable if plan.resumes_work else redo).append(plan.stage)
        payload.append(
            {
                "stage": plan.stage,
                "title": plan.title,
                "source_directory": str(plan.source_directory)
                if plan.source_directory
                else None,
                "runner_module": plan.runner_module,
                "checks": list(plan.checks),
                "command": list(plan.command),
                # What a RE-run of this stage would do. The user-facing question this
                # answers is "if I stop and start again, what gets redone?", which
                # previously had no answer except to start the run and read the log.
                "resume": _resume_payload(plan),
            }
        )
    _write_json_text(json.dumps(payload, indent=2) + "\n")
    if len(payload) > 1:
        print(
            f"\nResume on a re-run: {len(resumable)} of {len(payload)} stage(s) "
            f"skip completed work.",
            file=sys.stderr,
        )
        if resumable:
            print(f"  skips completed work : {', '.join(resumable)}", file=sys.stderr)
        if redo:
            print(f"  recomputes everything: {', '.join(redo)}", file=sys.stderr)
        # The numbers, for the stages that can produce them. Printed per stage
        # rather than summed: the totals are jobs of different kinds (a tracking
        # split is not a movie) and adding them would invent a unit.
        counted = [
            (p.stage, p.resume_preview)
            for p in payload_plans
            if p.resume_preview is not None
        ]
        if counted:
            print("\n  Of the work already on disk:", file=sys.stderr)
            for name, preview in counted:
                if preview.note:
                    # No count at all, and why: a stage its run would refuse
                    # (an invalid tracking setting) must not vanish
                    # from this list as if it had nothing to say.
                    print(f"    {name}: {preview.note}", file=sys.stderr)
                    continue
                extra = (
                    f", {preview.unknown} not yet answerable" if preview.unknown else ""
                )
                print(
                    f"    {name}: {preview.skip} job(s) would be SKIPPED, "
                    f"{preview.redo} REDONE{extra}",
                    file=sys.stderr,
                )
        # The command that exists for exactly this, and is not discoverable otherwise.
        print(
            "\nTo re-run only the analyses (keeping the upstream stages):\n"
            "  " + RE_ANALYSE_HINT,
            file=sys.stderr,
        )
    return 0


def _apply_progress_flag(args: argparse.Namespace) -> None:
    """Route the ``--progress`` flag to the env var the dashboard reads.

    Setting ``FRIENDCHIP_PROGRESS`` (rather than threading a param through every
    runner → run_jobs_parallel) keeps the live-dashboard knob a per-invocation
    display choice, not experiment config.
    """
    value = getattr(args, "progress", None)
    if value:
        os.environ["FRIENDCHIP_PROGRESS"] = str(value)


def _apply_runtime_overrides(
    config: dict[str, Any], args: argparse.Namespace, source_dir: Path | None
) -> list[str]:
    """Re-apply the flags that override the config FOR THIS RUN ONLY.

    Call after EVERY ``load_config``, not only the first. The interactive-repair
    path reloads the file once the webapp closes, and a reload restores exactly
    the values these flags exist to override — so ``--positions Pos01
    --interactive`` used to repair an unrelated setting and then silently run all
    twenty positions, while the process-global report scope still named Pos01 and
    the run wrote a one-position shard for a whole-experiment run.
    ``--source-dir`` was lost the same way.

    Returns the effective ``--positions`` selection, empty when the run covers
    whatever the config says. That return is the point: the report scope must be
    declared from the FINAL selection, once, rather than from whatever was
    requested before a reload could undo it.
    """
    if source_dir is not None:
        config.setdefault("paths", {})["source_directory"] = str(source_dir)
        config.setdefault("experiment", {})["source_directory"] = str(source_dir)
    pos_list = _positions_flag(args)
    if pos_list:
        from friendchip.runners._helpers import FILE_POSITIONS_KEY

        positions = config.setdefault("positions", {})
        # What the FILE selects stays readable: a declared excluded position is
        # checked against the experiment, not against this run's narrowing.
        # Runtime-only, never saved.
        config[FILE_POSITIONS_KEY] = list(positions.get("selected") or [])
        positions["selected"] = pos_list
    return pos_list


def _shown_position_refusal(config: Mapping[str, Any]) -> str | None:
    """Why the selected positions cannot run: one is a chamber's OLD shown name.

    ``Pos04.1`` (how chamber 1 of Pos04 was once shown) parses as position 1, so
    a selection holding it, from ``--positions`` or ``positions.selected``, would
    run another position silently; refused with the name to write, ``Pos04-01``.
    """
    from friendchip.runners._helpers import shown_chamber_refusal

    for name in (config.get("positions") or {}).get("selected") or []:
        why = shown_chamber_refusal(name)
        if why:
            return f"Refusing to run: positions selected {why}."
    return None


def _positions_flag(args: argparse.Namespace) -> list[str]:
    """The position names ``--positions`` gives, blanks dropped; empty when unset."""
    positions_arg = getattr(args, "positions", None) or ""
    return [p.strip() for p in str(positions_arg).split(",") if p.strip()]


def _positions_flag_refusal(stage: Any, args: argparse.Namespace) -> str | None:
    """Why ``--positions`` cannot narrow this stage, or None when it can.

    A stage whose positions another config key selects (bio2tiff: the selected
    Mark-and-Find groups) would ignore the flag and process every position,
    while the run scope declared from the flag recorded a one-position shard for
    the whole run. Refused rather than dropped: no generated script
    passes the flag to such a stage, so only a person typing it sees this.
    """
    selector = getattr(stage, "positions_selected_by", None)
    if not selector or not _positions_flag(args):
        return None
    return (
        f"Refusing --positions on {stage.name}: it exports every position of the "
        f"selected Mark-and-Find groups ({selector}). Choose the groups and their "
        "position ranges in the webapp's Bio2TIFF tab, then run "
        f"`friendchip {stage.name}` without --positions."
    )


@_stdout_is_json(
    lambda args: bool(
        getattr(args, "print_plan", False) or getattr(args, "dry_run", False)
    )
)
def run_stage_command(args: argparse.Namespace) -> int:
    """Run one pipeline stage, the command behind `friendchip <stage>`.

    With ``--interactive`` a missing config is created first.

    Args:
        args: The parsed command line.

    Returns:
        The stage's return code; 1 when the command was refused before it ran.
    """
    _apply_progress_flag(args)
    stage = get_stage(args.stage)
    # Before anything reads or writes: an interactive run would create the config
    # or open the webapp, and a declared run scope would mislabel the report.
    refusal = _positions_flag_refusal(stage, args)
    if refusal:
        print_error(refusal)
        return 1
    source_dir = args.source_dir.expanduser().resolve() if args.source_dir else None
    path = _config_path(args.config, source_dir)
    if not path.exists():
        if args.interactive:
            if source_dir is None:
                print_error(
                    "Refusing to create a config without an experiment source directory. "
                    "Pass --source-dir /path/to/experiment."
                )
                return 1
            source_error = _validate_source_dir(source_dir)
            if source_error:
                print_error(source_error)
                return 1
            location_error = _validate_config_write_location(path, source_dir)
            if location_error:
                print_error(location_error)
                return 1
            save_config(path, default_config(source_dir))
        else:
            print_error(f"Config not found: {path}")
            return 1
    config = load_stage_config(path)
    # --positions / --source-dir override the config for this run only (never
    # saved). Re-applied after the interactive reload below — see the helper.
    pos_list = _apply_runtime_overrides(config, args, source_dir)
    location_error = _validate_loaded_config_location(path, config)
    if location_error:
        print_error(location_error)
        return 1
    shown = _shown_position_refusal(config)
    if shown:
        print_error(shown)
        return 1
    # --dry-run / --print-plan emit a JSON plan on stdout for machine consumption;
    # an advisory line there corrupts the payload, so stay silent in those modes.
    if not (getattr(args, "dry_run", False) or getattr(args, "print_plan", False)):
        _warn_stale_config_for_stage(config, path, stage.name)
    issues = validate_stage(config, stage.name)
    if issues and args.interactive:
        active_source = source_dir or _source_dir_from_config(config)
        if active_source is None:
            print_error(
                "Refusing to edit config without paths.source_directory. "
                "Pass --source-dir /path/to/experiment."
            )
            return 1
        source_error = _validate_source_dir(active_source)
        if source_error:
            print_error(source_error)
            return 1
        location_error = _validate_config_write_location(path, active_source)
        if location_error:
            print_error(location_error)
            return 1
        print_info("Config is incomplete; opening the config webapp.")
        run_config_webapp(path, source_dir=active_source)
        config = load_stage_config(path)
        # The reload restored the file's own values, including the ones the
        # flags above were overriding.
        pos_list = _apply_runtime_overrides(config, args, source_dir)
        issues = validate_stage(config, stage.name)
    # Declared from the FINAL effective selection, after any interactive reload:
    # the reporter must be told this process covers PART of the stage so it
    # writes its own shard instead of overwriting the stage's record, and a scope
    # that outlived the selection it described would claim a shard for a run that
    # had quietly widened to everything. Only the CLI can know this at all —
    # after the override, a narrowed run and a one-position experiment have
    # identical config. Imported locally: this module keeps its imports lazy so
    # the read-only commands stay cheap (a test in the maintainers' suite pins it).
    if pos_list:
        from friendchip.stages.reports import clear_run_scope, set_run_scope

        set_run_scope(pos_list)
    try:
        return _run_stage_in_scope(args, config, stage, issues, path)
    finally:
        # The scope is a property of THIS invocation. Left set, it outlived the
        # command: a later report written in the same process (a test, or any
        # caller running more than one stage) became a partial shard, and a
        # reader looking for the stage's report found none.
        if pos_list:
            clear_run_scope()


def _run_stage_in_scope(
    args: argparse.Namespace,
    config: dict[str, Any],
    stage: Any,
    issues: list[Any],
    path: Path,
) -> int:
    """`run_stage_command` after its run scope is declared: plan, or run."""
    if args.print_plan or args.dry_run:
        # No resume count: this entry has no `resume` block, and counting walks the
        # stage's input tree (minutes over SMB) only to be discarded.
        plan = plan_stage(config, stage.name, count=False)
        _write_json_text(
            json.dumps(
                {
                    "stage": plan.stage,
                    "title": plan.title,
                    "runner_module": plan.runner_module,
                    "checks": list(plan.checks),
                    "command": list(plan.command),
                },
                indent=2,
            )
            + "\n"
        )
        return 1 if issues else 0
    if issues:
        for issue in issues:
            print_error(f"{issue.stage}: {issue.message}")
        print_info(
            "Run with --interactive or run `friendchip configure` to complete the config."
        )
        return 1
    test_suffix = " (test mode)" if args.test else ""
    console.rule(
        f"[friendchip.stage]{stage.title}{test_suffix}", style="friendchip.stage"
    )
    callback, progress = make_runner_callbacks(stage.name)
    _log_source_dir = _source_dir_from_config(config)
    _fh = (
        open_file_log(_log_source_dir, stage.name)
        if _log_source_dir and _log_source_dir.is_dir()
        else None
    )
    if getattr(args, "force", False):
        from friendchip.runners._helpers import FORCE_KEY

        config = {**config, FORCE_KEY: True}
    try:
        with progress:
            result = run_stage(
                config,
                stage.name,
                test=args.test,
                progress_callback=callback,
            )
    finally:
        if _fh:
            close_file_log(_fh)
    if stage.name == "bio2tiff":
        # Nothing under --test: a test run leaves the config as it was.
        patch = config_patch_to_save(result, test=args.test)
        if patch:
            # Onto the FILE as it is now, not the runtime config: that one holds
            # the in-memory legacy carry and the run's flags, and was read before
            # the export, so it would undo an edit made meanwhile. A
            # `--source-dir` the file disagrees with is not saved either: the
            # [INV-02] guard refuses, and the warning says what was not saved.
            try:
                if not path.exists():
                    raise FileNotFoundError(f"{path} was removed during the run")
                updated = apply_config_patch(load_config(path), patch)
                save_config(path, updated)
            except Exception as exc:  # noqa: BLE001 - besteffort
                print_warning(
                    "The exported positions and channels were not saved to "
                    f"{path}: {exc}"
                )
    _verdict = (result.details or {}).get("verdict")
    if stage.name == "data_quality" and isinstance(_verdict, dict):
        print_data_quality_verdict(_verdict)
    if result.message:
        if result.return_code == 0:
            print_success(result.message)
        else:
            print_error(result.message)
    return result.return_code


def run_movies_command(args: argparse.Namespace) -> int:
    """`friendchip movies`: render the timelapse movies the config's ``movies`` section
    describes.

    Args:
        args: The parsed command line.

    Returns:
        The renderer's return code; 1 when there is no config.
    """
    source_dir: Path | None = getattr(args, "source_dir", None)
    path = _config_path(args.config, source_dir)
    if not path.exists():
        print_error(f"Config not found: {path}")
        print_info(
            "Run `friendchip configure` to create a config, then use the Movies tab to customise settings."
        )
        return 1
    config = load_stage_config(path)
    if source_dir is not None:
        config.setdefault("paths", {})["source_directory"] = str(source_dir)
        config.setdefault("experiment", {})["source_directory"] = str(source_dir)
    module = importlib.import_module("friendchip.runners.movies")
    runner = getattr(module, "run")
    test_suffix = " (test mode)" if args.test else ""
    console.rule(f"[friendchip.stage]Movies{test_suffix}", style="friendchip.stage")
    callback, progress = make_runner_callbacks("movies")
    with progress:
        result = runner(config, test=args.test, progress_callback=callback)
    if not isinstance(result, StageResult):
        result = StageResult("movies", int(result))
    if not args.test:
        # The side tools skipped the stage report; `friendchip batch movies` reads
        # stage_status as its ONLY done-signal, so a run that writes no record
        # classifies as "not run" and fails the batch after succeeding. Test mode
        # stays unrecorded: a one-position render must not overwrite the record
        # of a full one.
        from friendchip.stages.reports import write_stage_result

        write_stage_result(config, result)
    notify_stage_result(config, result)
    if result.message:
        if result.return_code == 0:
            print_success(result.message)
        else:
            print_error(result.message)
    return result.return_code


def run_single_track_movie_command(args: argparse.Namespace) -> int:
    """`friendchip single-track-movie`: draw one cell's track as a two-panel movie, or
    three tracks as images with ``--multi-track``.

    Args:
        args: The parsed command line.

    Returns:
        The renderer's return code; 1 when there is no config.
    """
    source_dir: Path | None = getattr(args, "source_dir", None)
    path = _config_path(args.config, source_dir)
    if not path.exists():
        print_error(f"Config not found: {path}")
        print_info("Run `friendchip configure` to create a config first.")
        return 1
    config = load_stage_config(path)
    if source_dir is not None:
        config.setdefault("paths", {})["source_directory"] = str(source_dir)
        config.setdefault("experiment", {})["source_directory"] = str(source_dir)
    module = importlib.import_module("friendchip.runners.single_track_movie")
    runner = getattr(module, "run")
    console.rule("[friendchip.stage]Single-Track Movie[/]", style="friendchip.stage")
    callback, progress = make_runner_callbacks("single_track_movie")
    with progress:
        result = runner(
            config,
            test=args.test,
            progress_callback=callback,
            channel=args.channel,
            pos=args.pos,
            split=args.split,
            track_id=args.track_id,
            min_frames=args.min_frames,
            max_frames=args.max_frames,
            min_growth_rate=args.min_growth_rate,
            max_growth_rate=args.max_growth_rate,
            time_between_images_min=args.time_between_images_min,
            multi_track=args.multi_track,
            min_shared_frames=args.min_shared_frames,
            length_weight=args.length_weight,
        )
    if not isinstance(result, StageResult):
        result = StageResult("single_track_movie", int(result))
    if result.message:
        if result.return_code == 0:
            print_success(result.message)
        else:
            print_error(result.message)
    return result.return_code


def generate_slurm_command(args: argparse.Namespace) -> int:
    """`friendchip generate-slurm`: write the cluster scripts beside the experiment's
    config.

    A flag wins over the config's ``slurm`` section. The cluster path is worked out
    from the two share roots when it is not given.

    Args:
        args: The parsed command line.

    Returns:
        0 when the scripts were written, 1 with the reason otherwise.
    """
    path = _config_path(args.config)
    if not path.exists():
        print_error(f"Config not found: {path}")
        return 1
    config = load_config(path)
    source_dir = _source_dir_from_config(config)
    if source_dir is None:
        print_error("source_directory not set in config.")
        return 1

    slurm_cfg = dict(config.get("slurm") or {})
    if args.hpc_experiment_path:
        slurm_cfg["hpc_experiment_path"] = args.hpc_experiment_path
    if args.hpc_repo_dir:
        slurm_cfg["hpc_repo_dir"] = args.hpc_repo_dir
    if args.account:
        slurm_cfg["account"] = args.account
    if args.email:
        slurm_cfg["email"] = args.email
    if args.array_concurrency is not None:
        slurm_cfg["array_concurrency"] = args.array_concurrency
    if args.array_positions_per_task is not None:
        slurm_cfg["array_positions_per_task"] = args.array_positions_per_task
    if args.cuda_module:
        slurm_cfg["cuda_module"] = args.cuda_module

    # Derive the cluster path from the share roots when it was not given, and
    # SAY which route was taken. A path that appeared from nowhere is the kind
    # of status record this repo keeps banning: the user must be able to see
    # whether it was typed, translated, or defaulted.
    from friendchip.slurm import resolve_hpc_experiment_path

    resolved, how = resolve_hpc_experiment_path(config, slurm_cfg)
    if resolved:
        slurm_cfg["hpc_experiment_path"] = resolved
        print_info(f"HPC experiment path ({how}): {resolved}")
    if not slurm_cfg.get("hpc_experiment_path"):
        print_error(
            "HPC experiment path is required. Pass --hpc-experiment-path, set "
            "slurm.hpc_experiment_path, or set slurm.share_root_local + "
            f"slurm.share_root_hpc so it can be derived — {how}."
        )
        return 1
    if not slurm_cfg.get("hpc_repo_dir"):
        print_error(
            "The cluster repo directory is required: pass --hpc-repo-dir or set "
            "slurm.hpc_repo_dir. It is the directory that CONTAINS the FriendChip "
            "checkout: the script uses $HPC_REPO_DIR/FriendChip/pixi.toml."
        )
        return 1
    from friendchip.slurm import hpc_repo_dir_warning

    repo_warning = hpc_repo_dir_warning(str(slurm_cfg["hpc_repo_dir"]))
    if repo_warning:
        print_warning(repo_warning)

    try:
        written = write_slurm_scripts(source_dir, config, slurm_cfg)
    except Exception as exc:  # noqa: BLE001 - besteffort
        print_error(f"Failed to write SLURM scripts: {exc}")
        return 1

    for _name, path in written.items():
        print_success(f"Written: {path}")
    return 0


# Stages `friendchip reanalyse` runs, in dependency order. DERIVED from
# config.store.GROWTH_ANALYSIS_STAGE_ORDER rather than restated here: this was a
# second hand-maintained copy, and it drifted — it listed 11 stages while the
# run_pipeline.sh generator listed 6, so five analyses never ran on a normal
# pipeline invocation. The per-stage rationale lives with the tuple in store.py.
GROWTH_ANALYSIS_STAGES = tuple(stage for _env, stage in GROWTH_ANALYSIS_STAGE_ORDER)


#: Per role: what the pre-flight calls it, what running on would do, and how to
#: bind it. A dose-only refusal pools nothing, so it must not read as a grouping
#: problem; what `none` does comes from `ROLE_NONE_MEANS`.
_PRE_FLIGHT_ROLE_WORDS = {
    "group_by": (
        "grouping axis",
        "every grouped analysis would pool its levels into one group",
        "Bind the axis in analysis.factors.group_by",
    ),
    "dose": (
        "dose",
        "every dose-response view would be skipped",
        "Name the drug column in analysis.factors.dose",
    ),
}


def _reanalyse_pre_flight(config: dict, source_dir: Path | None) -> str | None:
    """Refuse the whole chain when a factor role cannot be bound.

    An unbound axis pools every grouped analysis at rc=0, replacing a real multi-level
    comparison with one group. Refuses ONLY on ``table.unresolved``, the
    resolver's record of a binding it declined to make — a choice between varying
    treatment factors (``"ambiguous"``), or an explicit name the experiment does not
    carry (``"unknown"``). Silent when nothing varies or ``group_by:
    none``. The header and the advice are worded per refused role, read from the
    record's keys: an unresolved ``dose`` alone skips dose-response and pools
    nothing.

    Args:
        config: The experiment config; ``analysis.factors`` binds the roles.
        source_dir: The experiment's source directory, or None (no refusal).

    Returns:
        The refusal text, or None when the chain may run.
    """
    if source_dir is None or not source_dir.is_dir():
        return None
    try:
        from friendchip.runners._helpers import POOLED, ROLE_NONE_MEANS, load_factors

        table = load_factors(source_dir, config)
    except Exception as exc:  # noqa: BLE001 - besteffort: a preflight may not abort a run
        logging.getLogger("friendchip.cli").debug("pre-flight skipped: %s", exc)
        return None
    if not table.unresolved:
        return None
    refused = [r for r in _PRE_FLIGHT_ROLE_WORDS if r in table.unresolved]
    names = [_PRE_FLIGHT_ROLE_WORDS[r][0] for r in refused]
    effects = [_PRE_FLIGHT_ROLE_WORDS[r][1] for r in refused]
    return "\n".join(
        [
            f"Refusing to run: this experiment's {' and '.join(names)} "
            f"{'are' if len(names) > 1 else 'is'} unresolved. Running on, "
            f"{', '.join(effects)}, and the run would still report success.",
            *(
                f"  analysis.factors.{role}: {reason}"
                for role, reason in sorted(table.unresolved.items())
            ),
            # Every warning naming a refused role, not only the ambiguous ones: an
            # unknown explicit name is refused the same way and carries the factor list.
            *(
                f"  {w}"
                for w in table.warnings
                if any(f"{role!r}" in w for role in table.unresolved)
            ),
            *(
                f"{_PRE_FLIGHT_ROLE_WORDS[role][2]} (or in the webapp's Pipeline "
                f"Settings), or set it to '{POOLED}' {ROLE_NONE_MEANS[role]}."
                for role in refused
            ),
        ]
    )


def _reanalyse_post_flight(config: dict) -> None:
    """Read this experiment's stage reports back and PRINT what is unfinished.

    Prints, never blocks, never changes the return code: a stale upstream can be
    intentional and a best-effort partial run keeps rc=0 by decision.
    Reporting only; a report can outlive its outputs, so it must never decide work
    ([INV-21]). Wholly best-effort: a post-flight that can fail is worse than none.

    """
    try:
        from friendchip.stages.reports import (
            STATUS_MISSING,
            STATUS_OK,
            read_stage_reports,
            stale_downstream,
            suspect_downstream,
        )

        rows = read_stage_reports(config)
        problems = [r for r in rows if r["status"] not in (STATUS_OK, STATUS_MISSING)]
        suspect = suspect_downstream(rows, config)
        stale = stale_downstream(rows, config)
        if not problems and not suspect and not stale:
            return
        print_warning(
            "Post-flight (`friendchip status` reads the same reports; this does "
            "not change the exit code):"
        )
        for row in problems:
            print_warning(f"  {row['stage']}: {row['status']}  {row['message']}"[:200])
        for stage, upstream in suspect:
            print_warning(
                f"  {stage} reported success but {upstream}, which it reads, did not"
            )
        for stage, upstream in stale:
            print_warning(
                f"  {stage} last ran before {upstream}, which it reads — stale"
            )
    except Exception as exc:  # noqa: BLE001 - besteffort: never fail a completed run
        logging.getLogger("friendchip.cli").debug(
            "reanalyse post-flight skipped: %s", exc
        )


def run_reanalyse_command(args: argparse.Namespace) -> int:
    """`friendchip reanalyse`: run every growth analysis in order on one experiment.

    It stops at the first stage that fails unless ``--keep-going`` is given.

    Args:
        args: The parsed command line.

    Returns:
        0 when every stage succeeded, non-zero otherwise.
    """
    _apply_progress_flag(args)
    path = _config_path(args.config)
    if not path.exists():
        print_error(f"Config not found: {path}")
        return 1
    config = load_stage_config(path)
    location_error = _validate_loaded_config_location(path, config)
    if location_error:
        print_error(location_error)
        return 1
    if getattr(args, "force", False):
        # Runtime-only, on a COPY: no runner calls save_config, and this key is
        # not in default_config(), so it can never reach the experiment's file.
        from friendchip.runners._helpers import FORCE_KEY

        config = {**config, FORCE_KEY: True}
    if getattr(args, "skip_movies", False):
        # Runtime-only, like --force: apply_config_patch returns a new dict ([INV-08])
        # and no runner calls save_config, so the file's `skip_movies: false` survives.
        # A per-RUN flag, not config: the movie stages dominate reanalyse wall-clock.
        # The summary figures are growth_analysis's, so nothing is lost.
        config = apply_config_patch(
            config,
            {
                "growth_movies": {"skip_movies": True},
                "growth_radius_movies": {"skip_movies": True},
            },
        )

    source_dir = _source_dir_from_config(config)

    refusal = _reanalyse_pre_flight(config, source_dir)
    if refusal:
        print_error(refusal)
        return 1

    failures: list[str] = []

    for stage_name in GROWTH_ANALYSIS_STAGES:
        stage = get_stage(stage_name)
        test_suffix = " (test mode)" if args.test else ""
        console.rule(
            f"[friendchip.stage]{stage.title}{test_suffix}", style="friendchip.stage"
        )
        callback, progress = make_runner_callbacks(stage_name)
        fh = (
            open_file_log(source_dir, stage_name)
            if source_dir and source_dir.is_dir()
            else None
        )
        try:
            with progress:
                result = run_stage(
                    config, stage_name, test=args.test, progress_callback=callback
                )
        finally:
            if fh:
                close_file_log(fh)
        _verdict = (result.details or {}).get("verdict")
        if stage_name == "data_quality" and isinstance(_verdict, dict):
            print_data_quality_verdict(_verdict)
        if result.message:
            if result.return_code == 0:
                print_success(result.message)
            else:
                print_error(result.message)
        if result.return_code != 0:
            failures.append(stage_name)
            if not args.keep_going:
                return result.return_code

    # growth_model used to be invoked here, outside the loop, because it was not a
    # registry stage. It is one now, so it comes through GROWTH_ANALYSIS_STAGES with
    # every sibling — which is the whole point: the list reanalyse walks and the list
    # run_pipeline.sh / batch / SLURM render are the SAME list.
    _reanalyse_post_flight(config)

    if failures:
        print_error(f"Failed stages: {', '.join(failures)}")
        return 1
    print_success("All growth analysis stages completed.")
    return 0


def run_cleanup_command(
    *,
    apply: bool = False,
    config_path: str | None = None,
    outlines: bool = False,
) -> int:
    """Remove the temporary files a killed run left behind.

    Files and directories only: ``native`` workers stop by themselves once their
    driver is gone, and nothing tells one from another user's process.

    With ``--config`` it also sweeps that experiment for:

    * mask, TIFF and denoised folders of a channel the sheet says holds no strain;
    * macOS junk, orphaned temps and staging directories;
    * the per-split tracking folders that a whole-movie tracking replaced;
    * stale cuts (``lineage/splits/<split>/``) of splits that
      ``growth_analysis.selected_splits`` leaves out.

    ``--outlines`` adds the outline files an earlier version wrote beside the
    masks: pipeline outputs, so only when asked.

    With a config, the temps are listed but never removed while a live run holds the
    config. The tracking folders, the cuts and the outline files are held back too.

    A dry run unless ``--apply``. Returns 1 when ``--apply`` left something behind,
    checked on disk.

    Args:
        apply: Delete what is found (``--apply``); ``False`` lists it only.
        config_path: Path to one experiment's ``friendchip_config.json`` (``--config``),
            to sweep it as listed above. ``None`` sweeps the temporary frame directories
            only.
        outlines: Also sweep that experiment's outline files (``--outlines``);
            refused without ``config_path``.
    """
    if outlines and not config_path:
        print_error(
            "--outlines needs --config <experiment>/friendchip_config.json: it "
            "sweeps one experiment's Segmentation_masks/."
        )
        return 1
    from friendchip.runners._helpers.cleanup import (
        cleanup,
        sweep_left_out_stale_cuts,
        sweep_macos_junk,
        sweep_orphan_temps,
        sweep_outline_files,
        sweep_superseded_tracking,
    )

    report = cleanup(apply=apply)
    absent = None
    junk = None
    temps = None
    superseded = None
    left_out_cuts = None
    outline_files = None
    live_pid: int | None = None
    if config_path:
        from friendchip.absent_channels import sweep_absent_channel_masks

        cfg_path = Path(config_path)
        config = load_config(cfg_path)
        absent = sweep_absent_channel_masks(config, apply=apply)
        experiment_root = source_dir_path(config)
        if experiment_root is not None:
            junk = sweep_macos_junk(experiment_root, apply=apply)
            # A live run's writes look exactly like orphans, so with one holding this
            # config the temps are listed and nothing is removed.
            from friendchip.batch import live_process_for

            live_pid = live_process_for(cfg_path)
            temps = sweep_orphan_temps(
                experiment_root, apply=apply and live_pid is None
            )
            # A live run may be the lineage that makes them superseded, or still
            # reading them: listed, none removed.
            superseded = sweep_superseded_tracking(
                experiment_root / "Tracking", apply=apply and live_pid is None
            )
            # A live run may be growth_analysis cutting them, or a stage
            # refusing them: listed, none removed.
            left_out_cuts = sweep_left_out_stale_cuts(
                config,
                experiment_root / "Tracking",
                apply=apply and live_pid is None,
            )
            if outlines:
                # A live run may be a segmentation from before 1.9.0 writing them,
                # or an accessory_masks whose record hashed them: listed, none
                # removed.
                outline_files = sweep_outline_files(
                    experiment_root, apply=apply and live_pid is None
                )

    if (
        report.empty
        and not (absent and (absent.found or absent.skipped))
        and not (junk and (junk.found or junk.skipped))
        and not (temps and (temps.found or temps.skipped))
        and not (superseded and (superseded.found or superseded.skipped))
        and not (left_out_cuts and (left_out_cuts.found or left_out_cuts.skipped))
        and not (
            outline_files
            and (outline_files.found or outline_files.orphans or outline_files.skipped)
        )
    ):
        print_success("Nothing to clean up.")
        return 0
    for d in report.frame_dirs:
        print_info(f"  frame temp:  {d}")
    if absent is not None:
        _print_absent_channels(absent, apply=apply)
    if junk is not None:
        _print_macos_junk(junk, apply=apply)
    if temps is not None:
        _print_orphan_temps(temps, apply=apply, live_pid=live_pid)
    if superseded is not None:
        _print_superseded_tracking(superseded, apply=apply, live_pid=live_pid)
    if left_out_cuts is not None:
        _print_left_out_stale_cuts(left_out_cuts, apply=apply, live_pid=live_pid)
    if outline_files is not None:
        _print_outline_files(outline_files, apply=apply, live_pid=live_pid)
    if not report.empty:
        if report.failures:
            print_warning(report.summary())
        else:
            print_success(report.summary())
    # A deletion that left the tree on disk is an actionable failure, not a
    # footnote under a success line: the caller asked for the space back and a
    # non-writable subdirectory or an I/O error means it did not get it.
    for failed_dir, reason in report.failures:
        print_error(f"  could not remove: {failed_dir}  ({reason})")
    if not apply:
        print_info("Dry run — re-run with --apply to remove.")
        return 0
    failed = (
        report.failures
        or (absent and absent.failures)
        or (junk and junk.failures)
        or (temps and temps.failures)
        or (superseded and superseded.failures)
        or (left_out_cuts and left_out_cuts.failures)
        or (outline_files and outline_files.failures)
    )
    return 1 if failed else 0


def _print_outline_files(found: Any, *, apply: bool, live_pid: int | None) -> None:
    """Outline files of an earlier version: a capped list of folders, the count and
    total size, the orphans kept, and what accessory_masks says afterwards."""
    shown = 20
    folders = list(found.per_dir.items())
    for folder, n in folders[:shown]:
        print_info(f"  outlines:    {folder}/  ({n} file(s))")
    if len(folders) > shown:
        print_info(f"  ... and {len(folders) - shown} more folder(s)")
    what = (
        f"outline file(s) of an earlier version in {len(folders)} mask folder(s), "
        f"which no stage reads, {found.bytes_found / 2**20:.1f} MiB"
    )
    if found.found:
        if live_pid is not None:
            print_warning(
                f"{len(found.found)} {what}, listed, none removed: a run is live for "
                f"this config (pid {live_pid}). Re-run when it ends."
            )
        elif apply:
            line = (
                f"Removed: {len(found.removed)} of {len(found.found)} outline "
                f"file(s) of an earlier version in {len(folders)} mask folder(s)"
            )
            (print_warning if found.failures else print_success)(line)
        else:
            print_success(f"Would remove: {len(found.found)} {what}")
        if found.accessory_dirs:
            print_warning(
                f"{len(found.accessory_dirs)} of these folder(s) hold an "
                "accessory_masks record made from the outline files. Once they are "
                'removed, `friendchip verify accessory_masks` reads "inputs '
                'changed" there until accessory_masks runs once more; that run '
                "writes identical shadow masks."
            )
    for path in found.orphans[:shown]:
        print_warning(f"  left: {path}  (no mask of the same name beside it)")
    if len(found.orphans) > shown:
        print_warning(f"  ... and {len(found.orphans) - shown} more left")
    for path, why in found.skipped:
        print_warning(f"  left: {path}/  ({why})")
    for path, reason in found.failures[:shown]:
        print_error(f"  could not remove: {path}  ({reason})")
    if len(found.failures) > shown:
        print_error(f"  ... and {len(found.failures) - shown} more not removed")


def _print_absent_channels(absent: Any, *, apply: bool) -> None:
    """No-strain channel directories: each one found, what was removed, what was not,
    and what was left because a symbolic link reaches it."""
    for d, n in absent.found:
        print_info(f"  no strain:   {d}  ({n} file(s))")
    for d, why in absent.skipped:
        print_warning(f"  left: {d}/  ({why})")
    if not absent.found:
        return
    what = "(masks, TIFFs, denoised) for channel(s) with no declared strain"
    if apply:
        # Counted per item from what disk confirmed gone, never found − failures.
        total = sum(n for _, n in absent.removed)
        line = (
            f"Removed: {len(absent.removed)} of {len(absent.found)} dir(s) {what}, "
            f"{total} file(s)"
        )
        (print_warning if absent.failures else print_success)(line)
    else:
        total = sum(n for _, n in absent.found)
        print_success(
            f"Would remove: {len(absent.found)} dir(s) {what}, {total} file(s)"
        )
    for d, reason in absent.failures:
        print_error(f"  could not remove: {d}  ({reason})")


def _print_orphan_temps(temps: Any, *, apply: bool, live_pid: int | None) -> None:
    """Atomic-writer temps and staging directories a killed run left: a capped list,
    what was held back. A directory is shown with a trailing ``/``."""

    def shown_as(path: Path) -> str:
        return f"{path}/" if path.is_dir() and not path.is_symlink() else str(path)

    shown = 20
    for path in temps.found[:shown]:
        print_info(f"  orphan temp: {shown_as(path)}")
    if len(temps.found) > shown:
        print_info(f"  ... and {len(temps.found) - shown} more")
    if temps.found:
        if live_pid is not None:
            print_warning(
                f"{len(temps.found)} orphan temp file(s)/dir(s) listed, none removed: "
                f"a run is live for this config (pid {live_pid}), and its writes look "
                "the same. Re-run when it ends."
            )
        elif apply:
            print_success(
                f"Removed: {len(temps.removed)} of {len(temps.found)} orphan temp "
                f"file(s)/dir(s), {temps.bytes_found} bytes found"
            )
        else:
            print_success(
                f"Would remove: {len(temps.found)} orphan temp file(s)/dir(s), "
                f"{temps.bytes_found} bytes"
            )
    for path, why in temps.skipped:
        print_warning(f"  left: {shown_as(path)}  ({why})")
    for path, reason in temps.failures:
        print_error(f"  could not remove: {shown_as(path)}  ({reason})")


def _print_superseded_tracking(
    found: Any, *, apply: bool, live_pid: int | None
) -> None:
    """Per-split tracking folders a whole-movie tracking replaced: a capped list,
    the total size, what was held back and why."""
    shown = 20
    for path in found.found[:shown]:
        print_info(f"  superseded:  {path}/  ({found.sizes[path] / 2**20:.0f} MiB)")
    if len(found.found) > shown:
        print_info(f"  ... and {len(found.found) - shown} more")
    what = (
        f"per-split tracking folder(s) superseded by their channel's whole-movie "
        f"tracking and lineage, {found.bytes_found / 2**30:.1f} GiB"
    )
    if found.found:
        if live_pid is not None:
            print_warning(
                f"{len(found.found)} {what}, listed, none removed: a run is live for "
                f"this config (pid {live_pid}). Re-run when it ends."
            )
        elif apply:
            freed = sum(found.sizes[p] for p in found.removed) / 2**30
            line = (
                f"Removed: {len(found.removed)} of {len(found.found)} per-split "
                f"tracking folder(s) superseded by their channel's whole-movie "
                f"tracking and lineage, {freed:.1f} GiB reclaimed"
            )
            (print_warning if found.failures else print_success)(line)
        else:
            print_success(f"Would remove: {len(found.found)} {what}")
    for path, why in found.skipped[:shown]:
        print_warning(f"  left: {path}/  ({why})")
    if len(found.skipped) > shown:
        print_warning(f"  ... and {len(found.skipped) - shown} more left")
    for path, reason in found.failures:
        print_error(f"  could not remove: {path}/  ({reason})")


def _print_left_out_stale_cuts(
    found: Any, *, apply: bool, live_pid: int | None
) -> None:
    """Stale split cuts of splits growth_analysis leaves out: each with why a stage
    refuses it, what was held back and why."""
    shown = 20
    for path in found.found[:shown]:
        print_info(f"  stale cut:   {path}/  ({found.reasons[path]})")
    if len(found.found) > shown:
        print_info(f"  ... and {len(found.found) - shown} more")
    what = (
        "stale split cut(s) of split(s) growth_analysis.selected_splits leaves "
        "out, which every stage refuses and no stage cuts again"
    )
    if found.found:
        if live_pid is not None:
            print_warning(
                f"{len(found.found)} {what}, listed, none removed: a run is live for "
                f"this config (pid {live_pid}). Re-run when it ends."
            )
        elif apply:
            line = (
                f"Removed: {len(found.removed)} of {len(found.found)} {what}; the "
                "stages now skip those splits"
            )
            (print_warning if found.failures else print_success)(line)
        else:
            print_success(f"Would remove: {len(found.found)} {what}")
    for path, why in found.skipped[:shown]:
        print_warning(f"  left: {path}/  ({why})")
    if len(found.skipped) > shown:
        print_warning(f"  ... and {len(found.skipped) - shown} more left")
    for path, reason in found.failures:
        print_error(f"  could not remove: {path}/  ({reason})")


def _print_macos_junk(junk: Any, *, apply: bool) -> None:
    """One experiment's macOS junk: a capped list, a count per kind, what was left."""
    shown = 20
    for path in junk.found[:shown]:
        print_info(f"  macOS junk:  {path}")
    if len(junk.found) > shown:
        print_info(f"  ... and {len(junk.found) - shown} more")
    if junk.found:
        ds_store = sum(p.name == ".DS_Store" for p in junk.found)
        kinds = f"{ds_store} .DS_Store, {len(junk.found) - ds_store} AppleDouble"
        if apply:
            print_success(
                f"Removed: {len(junk.removed)} of {len(junk.found)} macOS junk "
                f"file(s) ({kinds}), {junk.bytes_found} bytes found"
            )
        else:
            print_success(
                f"Would remove: {len(junk.found)} macOS junk file(s) ({kinds}), "
                f"{junk.bytes_found} bytes"
            )
        print_info(
            "  Where a lineage or data_quality record counted junk in a channel "
            "directory, that stage re-runs there once on its next run."
        )
    for path, why in junk.skipped:
        print_warning(f"  left, not verified as junk: {path}  ({why})")
    for path, reason in junk.failures:
        print_error(f"  could not remove: {path}  ({reason})")


def run_verify_command(args: argparse.Namespace) -> int:
    """`friendchip verify`: check that a stage's outputs are on disk and belong to the
    current settings.

    Args:
        args: The parsed command line.

    Returns:
        0 when they are, 1 with what is missing or stale otherwise.
    """
    path = _config_path(args.config)
    if not path.exists():
        print_error(f"Config not found: {path}")
        return 1
    config = load_stage_config(path)
    location_error = _validate_loaded_config_location(path, config)
    if location_error:
        print_error(location_error)
        return 1
    stage = get_stage(args.stage)
    console.rule(f"[friendchip.stage]Verifying {stage.title}", style="friendchip.stage")
    result = verify_stage(config, args.stage, test=args.test)
    if result.return_code == 0:
        print_success(result.message)
    else:
        print_error(result.message)
    if (result.details or {}).get("config_refused"):
        _log_refused_verify(config, stage.name, result.message)
    return min(result.return_code, 1)


def _log_refused_verify(config: dict[str, Any], stage_name: str, message: str) -> None:
    """Keep a refused verification's reason in ``Logs/<time>_verify_<stage>.log``.

    No stage report is written for one, so nothing else on disk says it happened. To the file only: the terminal has just been told.
    """
    source_dir = _source_dir_from_config(config)
    if not source_dir or not source_dir.is_dir():
        return
    try:
        handler = open_file_log(source_dir, f"verify_{stage_name}")
    except OSError as exc:  # a read-only experiment can still be verified
        print_warning(f"No log file written: {exc}")
        return
    try:
        handler.handle(
            logging.makeLogRecord(
                {
                    "name": "friendchip.verify",
                    "levelno": logging.WARNING,
                    "levelname": "WARNING",
                    "msg": message,
                }
            )
        )
    finally:
        close_file_log(handler)


#: How many directories up from a table `growth-model --growth-data` looks for
#: the experiment's `friendchip_config.json`.
EXPERIMENT_CONFIG_LEVELS_UP = 3


def _experiment_config_beside(data_path: Path) -> Path | None:
    """The `friendchip_config.json` of the experiment *data_path* sits in, or None.

    Bounded to `EXPERIMENT_CONFIG_LEVELS_UP` levels up, which covers a scope's table,
    `<experiment>/Growth_rates_analysis/<scope>/growth_data.csv`, and the file
    sitting directly in the experiment dir. The config's directory is the
    experiment's source directory ([INV-02]).
    """
    for parent in list(data_path.parents)[:EXPERIMENT_CONFIG_LEVELS_UP]:
        candidate = parent / DEFAULT_CONFIG_FILENAME
        if candidate.is_file():
            return candidate
    return None


def _experiment_settings_beside(data_path: Path) -> tuple[dict | None, str | None]:
    """The experiment config next to *data_path*, and the type it records.

    `--expt-config` is a manual override of a fact the experiment already states
    in `general.experiment_type`, and nothing was reading it: run standalone,
    `growth-model` fell back to generic GFP/mCherry colours and labels, while the
    SAME stage under `reanalyse` got `ProtAux` from the config — one experiment,
    two differently-coloured figures, decided by how the command was invoked and
    said nowhere. That is the case the comment in the loop below already rules
    out for the output directory; the colours escaped it (found 2026-08-19 by the
    user looking at the figures).

    Found by `_experiment_config_beside`. Returns `(None, None)` when there is no
    config to read — a hand-assembled CSV outside any experiment is legitimate,
    and the generic colours are then the right answer.
    """
    candidate = _experiment_config_beside(data_path)
    if candidate is None:
        return None, None
    try:
        cfg = load_config(candidate)
    except (OSError, ValueError) as exc:
        print_warning(f"Could not read {candidate}: {exc}")
        return None, None
    declared = (cfg.get("general") or {}).get("experiment_type")
    return cfg, str(declared) if declared else None


def _expt_config_in(data_path: Path) -> str | None:
    """The experiment type recorded on an aggregate's rows, if they agree.

    `growth_aggregate` writes `expt_config` per row from each member's own
    declaration. Disagreement is possible in principle (a study mixing ProtAux
    and AuxAux), and there is no right answer then — so say nothing rather than
    pick one, and let the caller's generic palette stand.
    """
    import pandas as pd

    try:
        col = pd.read_csv(data_path, usecols=["expt_config"])["expt_config"]
    except (OSError, ValueError, KeyError):
        return None
    seen = {str(v).strip() for v in col.dropna().unique() if str(v).strip()}
    if len(seen) != 1:
        if len(seen) > 1:
            print_info(
                f"The aggregate mixes experiment types ({', '.join(sorted(seen))}); "
                "using the generic channel labels rather than choosing one."
            )
        return None
    return seen.pop()


def _has_scope_column(data_path: Path) -> bool:
    """Does the growth table carry a `scope` column (an aggregate's rows do)?

    Args:
        data_path: The growth table; an unreadable one answers False.
    """
    import pandas as pd

    from friendchip.io.scopes import SCOPE_COLUMN

    try:
        return SCOPE_COLUMN in pd.read_csv(data_path, nrows=0).columns
    except (OSError, ValueError):
        return False


def _as_mic(record: object, key: str) -> float:
    """One MIC field as a float, or NaN — a record may be absent or non-numeric."""
    value = record.get(key) if isinstance(record, dict) else None
    try:
        return float(value)  # ty: ignore[invalid-argument-type]
    except (TypeError, ValueError):
        return float("nan")


def run_growth_model_command(args: argparse.Namespace) -> int:
    """`friendchip growth-model`: fit the dose-response curve to a pooled table or to one
    experiment's growth table.

    Each scope the table holds is fitted on its own.

    Args:
        args: The parsed command line.

    Returns:
        0 when the fits were written or no dose applies, non-zero otherwise.
    """
    from friendchip.runners._helpers import fit_usability, resolve_expt_config
    from friendchip.runners.growth_model import (
        OUTPUT_DIR_NAME,
        UNIFIED_CSV_NAME,
        coupled_exclusions,
        gate_notes,
        iter_channel_entries,
        no_dose_reason,
        run_from_paths,
        scoped_table_refusal,
        sparse_exclusions,
        unscoped_table_refusal,
    )

    # Resolve data path from --base-dir or --growth-data
    if args.base_dir is not None:
        base_dir = args.base_dir.expanduser().resolve()
        if not base_dir.is_dir():
            print_error(f"Base directory does not exist: {base_dir}")
            return 1
        data_path = base_dir / UNIFIED_CSV_NAME
        if not data_path.exists():
            print_error(
                f"{UNIFIED_CSV_NAME} not found in {base_dir}. "
                "Run `friendchip aggregate` first."
            )
            return 1
        out_root = base_dir
    elif args.growth_data is not None:
        data_path = args.growth_data.expanduser().resolve()
        if not data_path.exists():
            print_error(f"Data file not found: {data_path}")
            return 1
        out_root = table_home(data_path)
    else:
        print_error("Provide either --base-dir or --growth-data.")
        return 1
    # --output-dir stands in for the study/experiment directory, so the tree under
    # it is the one the default writes: `[<scope>/]growth_model/` for the fits and
    # their summary figures. Treated as the growth_model directory
    # itself, everything landed in its PARENT.
    if args.output_dir:
        out_root = args.output_dir.expanduser().resolve()
        # A scope directory's `growth_model/` is the stage's verified tree: the
        # same file names, checked against a record this command does not write.
        # The command never writes there.
        if is_scope(out_root.name):
            print_error(
                f"--output-dir is named like a scope ('{out_root.name}'), and that "
                "directory's growth_model/ belongs to the growth_model stage. Give "
                "the experiment's analysis directory, or one not named like a scope."
            )
            return 1
    # A table with no scope, fitted into an experiment's analysis directory, would
    # share `growth_model/` with the scope tables' fits and clear them in a split
    # without a dose; one with a `scope` column would write into, and clear, the
    # stage's `<scope>/growth_model/`. Both refused before the no-dose
    # skip below, nothing touched.
    has_scope_column = _has_scope_column(data_path)
    refusal = unscoped_table_refusal(
        data_path, out_root, has_scope_column=has_scope_column
    ) or scoped_table_refusal(data_path, out_root, has_scope_column=has_scope_column)
    if refusal:
        print_error(refusal)
        return 1
    out_dir = out_root / OUTPUT_DIR_NAME
    # One experiment's scope table has no `scope` column; the fit takes the scope
    # from the table's directory and puts it in every file name, in the root
    # `growth_model/`, so two scopes fitted this way do not replace each other.
    dir_scope = table_scope(data_path) if args.growth_data is not None else None
    if dir_scope is not None and not _has_scope_column(data_path):
        print_info(
            f"Fitting scope '{dir_scope}' (from the table's directory); its name is "
            f"in every file name under {out_dir}"
        )

    cm_path = args.cm_csv.expanduser().resolve() if args.cm_csv else None
    # An explicit flag still wins; otherwise take what the experiment declares,
    # so this command and `reanalyse` draw the same figure.
    expt_settings, _declared_type = _experiment_settings_beside(data_path)
    # The experiment's source directory is its config's ([INV-02]). Given to the
    # fit, it reads the sample sheet and the cell identity there, as the stage
    # does, so the two entry points group one experiment's channels alike.
    config_file = _experiment_config_beside(data_path)
    source_dir = (
        config_file.parent if expt_settings is not None and config_file else None
    )
    # The stage's own gate, read the same way: with the factors known and no
    # numeric dose bound, a dose-response fit does not apply. Without it this
    # command fitted the grouping factor in the dose's place. An
    # explicit `--cm-csv` is the user naming the dose, so it wins, as an explicit
    # `--expt-config` does.
    if expt_settings is not None and source_dir is not None and cm_path is None:
        no_dose = no_dose_reason(expt_settings, source_dir)
        if no_dose:
            print_info(
                f"Growth model does not apply to this experiment: {no_dose} "
                "(analysis.factors.dose)."
            )
            return 0
    # The type through the stage's door (`growth_significance.expt_config`, then
    # `general.experiment_type`, then the sample sheet). A STUDY root
    # holds a registry and outputs, no sheet and no config, so nothing "beside the
    # data" states a type there and the figure fell back to the generic
    # GFP/mCherry palette — while the same data plotted per-experiment said
    # Prototroph/Auxotroph. `aggregate` carries the members' declaration on the
    # rows; read it when nothing nearer states one.
    expt_config = args.expt_config
    if not expt_config and expt_settings is not None and source_dir is not None:
        expt_config = resolve_expt_config(
            expt_settings, source_dir, "growth_significance"
        )
        if expt_config:
            print_info(f"Using experiment type '{expt_config}' from the experiment")
    if not expt_config:
        expt_config = _expt_config_in(data_path)
        if expt_config:
            print_info(f"Using experiment type '{expt_config}' from the aggregate")

    from friendchip.runners._helpers import resolve_growth_metrics

    metrics = resolve_growth_metrics(args.metric)

    console.rule("[friendchip.stage]Growth Model[/]", style="friendchip.stage")

    def _cb(msg: str) -> None:
        print_info(msg)

    total_outputs = 0
    failures: list[str] = []
    # A deliberate "does not apply" is its own outcome, kept apart from a failure
    # and from "produced nothing": run_from_paths already returns skipped=True with
    # a reason for a categorical or zero-less axis, and the config-driven stage
    # returns rc=0 for it. The CLI ignored that flag and reported the same rc=1 as
    # a real error.
    not_applicable: list[tuple[str, str]] = []
    # The sparse-channel gate reads cells, not a rate: the same rows are left
    # out under every metric, so they are named once per scope below.
    sparse_seen: dict[str | None, set[str]] = {}
    # The same for what a prototroph / auxotroph partner below the gate took out
    # of the level statistics with it.
    coupled_seen: dict[str | None, set[str]] = {}
    # A member's declared exclusion, with its reason, named once.
    declared_seen: dict[str, str] = {}
    # An acquisition data_quality judged untrustworthy, named once.
    dq_seen: dict[str | None, set[str]] = {}
    # What a gate could not do (the sparse gate's "could not run", the coupled
    # gate's "not applied"), per scope and split: the fit records it unlogged,
    # once per metric, so it is said here once per split.
    notes_seen: dict[tuple[str | None, str], list[str]] = {}
    for metric in metrics:
        # One directory for both trajectories — the metric is a filename token
        # (decorate_output_name), so they cannot collide. Mirrors the reanalyse
        # path above; the two must agree or the same command writes two tree
        # shapes depending on how it was invoked.
        metric_out = out_dir
        console.rule(f"[friendchip.stage]{metric}[/]", style="friendchip.stage")
        try:
            stats = run_from_paths(
                data_path,
                cm_path=cm_path,
                out_dir=metric_out,
                expt_config=expt_config,
                config=expt_settings,
                source_dir=source_dir,
                metric=metric,
                mic_threshold=args.mic_threshold,
                progress_callback=_cb,
            )
        except FileNotFoundError as exc:
            print_error(str(exc))
            return 1
        except ValueError as exc:
            # A missing metric column (e.g. an older growth_data.csv without the
            # signed column) shouldn't abort the other trajectory.
            print_warning(f"Skipping {metric}: {exc}")
            failures.append(metric)
            continue
        except Exception as exc:  # noqa: BLE001 - boundary
            print_error(f"Growth model failed for {metric}: {exc}")
            return 1

        for scope_name, dropped in sparse_exclusions(stats).items():
            sparse_seen.setdefault(scope_name, set()).update(dropped)
        for scope_name, dropped in coupled_exclusions(stats).items():
            coupled_seen.setdefault(scope_name, set()).update(dropped)
        for scope_name, by_split in gate_notes(stats).items():
            for split_key, note in by_split.items():
                held = notes_seen.setdefault((scope_name, split_key), [])
                if note not in held:
                    held.append(note)
        declared_seen.update(stats.get("declared_excluded") or {})
        for scope_name, scope_stats in (stats.get("scopes") or {}).items():
            if isinstance(scope_stats, dict):
                declared_seen.update(scope_stats.get("declared_excluded") or {})
                dq_seen.setdefault(scope_name, set()).update(
                    scope_stats.get("dq_untrustworthy_excluded") or []
                )
        if not stats.get("scopes") and stats.get("dq_untrustworthy_excluded"):
            dq_seen.setdefault(None, set()).update(stats["dq_untrustworthy_excluded"])

        if stats.get("skipped"):
            reason = str(
                stats.get("skipped_reason") or "the dose factor does not apply"
            )
            print_info(f"[{metric}] not applicable — {reason}")
            not_applicable.append((metric, reason))
            continue

        # A split run nests both maps under the split label. Ask the producer
        # which shape it returned rather than assuming the flat one.
        def _named(split: str | None, channel: str) -> str:
            return f"{split}/{channel}" if split else channel

        # The figures' ok / provisional / refused contract (`fit_usability`): an
        # `unconstrained` fit is provisional, not failed, and its model MIC is
        # tagged so it never reads as a measured one.
        fits = [
            (_named(sp, ch), fit_usability(st))
            for sp, ch, st in iter_channel_entries(stats.get("fit_status"))
        ]
        fit_ok = [name for name, verdict in fits if verdict == "ok"]
        fit_provisional = [name for name, verdict in fits if verdict == "provisional"]
        fit_skip = [name for name, verdict in fits if verdict == "refused"]
        if fit_ok:
            print_success(f"[{metric}] Greulich fit ok: {', '.join(fit_ok)}")
        if fit_provisional:
            print_warning(
                f"[{metric}] Greulich fit provisional (unconstrained): "
                f"{', '.join(fit_provisional)}"
            )
        if fit_skip:
            print_warning(
                f"[{metric}] Greulich fit skipped/failed: {', '.join(fit_skip)}"
            )
        mic = stats.get("mic", {})
        if mic:
            thr = stats.get("mic_threshold", 0.01)
            parts = [
                f"{_named(sp, ch)}: model={_as_mic(d, 'mic_model'):.3g}"
                + (
                    " (provisional)"
                    if isinstance(d, dict)
                    and d.get("mic_model_usability") == "provisional"
                    else ""
                )
                + f" data={_as_mic(d, 'mic_data'):.3g}"
                for sp, ch, d in iter_channel_entries(mic)
            ]
            print_info(f"[{metric}] MIC (@{thr:g} growth) — " + "; ".join(parts))
        # BOTH declared artifact families. `plots_written` is the fit's own output;
        # the normalised growth-rate summaries live in `normalised_plots` (in the
        # same `growth_model/<split>/` since growth_model took them over),
        # and counting only the first made a valid
        # single-experiment run whose splits are all outside `dose_splits` — every
        # control summary written, no fit file — end at "No growth-model outputs
        # produced" and rc=1.
        summary_files = [Path(p) for p in (stats.get("normalised_plots") or [])]
        # A study's scope that does not apply to this metric is named
        # with its reason, never among the scopes written to.
        scope_stats = stats.get("scopes") or {}
        for scope_name, entry in scope_stats.items():
            if isinstance(entry, dict) and entry.get("skipped"):
                print_info(
                    f"[{metric}] {scope_name} not fitted — "
                    f"{entry.get('skipped_reason') or 'skipped'}"
                )
        fitted_scopes = [
            name
            for name, entry in scope_stats.items()
            if not (isinstance(entry, dict) and entry.get("skipped"))
        ]
        print_success(
            f"[{metric}] {len(stats['plots_written'])} fit output(s) written to "
            + (
                f"{metric_out.parent}/<scope>/{metric_out.name} for "
                f"{', '.join(fitted_scopes)}"
                if scope_stats
                else str(metric_out)
            )
        )
        if summary_files:
            dest = summary_files[0].parent
            if len({p.parent for p in summary_files}) > 1:
                dest = Path(os.path.commonpath([str(p.parent) for p in summary_files]))
            print_success(
                f"[{metric}] {len(summary_files)} growth-rate summary figure(s) "
                f"written to {dest}"
            )
        total_outputs += len(stats["plots_written"]) + len(summary_files)

        # A study's interface scopes are fitted and drawn by `run_from_paths`
        # itself, one `<scope>/` tree each.

    for where, reason in sorted(declared_seen.items()):
        print_warning(f"Left out by declaration: {where} — {reason}")
    for scope_name, dq_dropped in dq_seen.items():
        if dq_dropped:
            print_warning(
                f"Left out, data_quality verdict 'not trustworthy'"
                f"{f' [{scope_name}]' if scope_name else ''}: "
                + ", ".join(sorted(dq_dropped))
            )
    for scope_name, dropped in sparse_seen.items():
        print_warning(
            f"Excluded sparse channel(s){f' [{scope_name}]' if scope_name else ''} "
            f"(below growth_analysis.min_cells_per_frame): {', '.join(sorted(dropped))}"
        )
    for scope_name, dropped in coupled_seen.items():
        print_warning(
            f"Excluded with a sparse partner{f' [{scope_name}]' if scope_name else ''} "
            f"(prototroph / auxotroph pair, the partner is below "
            f"growth_analysis.min_cells_per_frame): {', '.join(sorted(dropped))}"
        )
    for (scope_name, split_key), held in notes_seen.items():
        for note in held:
            # Each note names its gate ("sparse-channel gate: ...", "coupled
            # gate not applied: ..."), so it is printed as it is. "root" is the
            # notes' key for a table without splits.
            where = "Unsplit table" if split_key == "root" else f"Split {split_key}"
            print_warning(f"{where}{f' [{scope_name}]' if scope_name else ''}: {note}")
    if failures:
        print_warning(f"Skipped metric(s): {', '.join(failures)}")
    if total_outputs:
        return 0
    # Nothing was written. Which of the three reasons it was decides the status:
    # a read/column error is a failure, an inapplicable axis is not.
    if failures:
        print_error(
            f"No growth-model outputs produced; every metric was skipped on a data "
            f"error ({', '.join(failures)})."
        )
        return 1
    if not_applicable:
        print_info(
            "Growth model does not apply to this experiment: "
            + "; ".join(f"{m} — {r}" for m, r in not_applicable)
        )
        return 0
    print_error(
        f"No growth-model outputs produced (tried metric(s): {', '.join(metrics)})."
    )
    return 1


def run_growth_significance_multi_command(args: argparse.Namespace) -> int:
    """`friendchip growth-significance-multi`: test growth across the experiments of a
    pooled table, one scope at a time.

    Args:
        args: The parsed command line.

    Returns:
        0 when the tests were written, non-zero otherwise.
    """
    from friendchip.runners.growth_significance_multi import (
        OUTPUT_DIR_NAME,
        UNIFIED_CSV_NAME,
        run_from_paths,
        scoped_table_refusal,
        unscoped_table_refusal,
    )

    if args.base_dir is not None:
        base_dir = args.base_dir.expanduser().resolve()
        if not base_dir.is_dir():
            print_error(f"Base directory does not exist: {base_dir}")
            return 1
        data_path = base_dir / UNIFIED_CSV_NAME
        if not data_path.exists():
            print_error(
                f"{UNIFIED_CSV_NAME} not found in {base_dir}. "
                "Run `friendchip aggregate` first."
            )
            return 1
        out_root = base_dir
    else:
        data_path = args.growth_data.expanduser().resolve()
        if not data_path.exists():
            print_error(f"Data file not found: {data_path}")
            return 1
        out_root = table_home(data_path)
    # `--output-dir` stands in for the study/experiment directory, as growth-model's
    # does: each scope lands in `<dir>/<scope>/growth_significance_multi/`. Treated
    # as the analysis directory itself, the scope level went ABOVE it, so every
    # scope landed beside the named directory, never in it.
    if args.output_dir:
        out_root = args.output_dir.expanduser().resolve()
        # Each scope gets its own level under this directory, so one named like a
        # scope would file a scope's result inside another scope's.
        if is_scope(out_root.name):
            print_error(
                f"--output-dir is named like a scope ('{out_root.name}'), which "
                "would file one scope inside another. Give the study or experiment "
                "analysis directory, or a directory not named like a scope."
            )
            return 1
    # A table with no scope is read as the whole chamber: in an experiment's
    # analysis directory it would replace the whole chamber's own results there;
    # one with a `scope` column would replace, and clear, every scope's results
    # there. Both refused before anything is touched, as
    # growth-model's are.
    has_scope_column = _has_scope_column(data_path)
    refusal = unscoped_table_refusal(
        data_path, out_root, has_scope_column=has_scope_column
    ) or scoped_table_refusal(data_path, out_root, has_scope_column=has_scope_column)
    if refusal:
        print_error(refusal)
        return 1
    out_dir = out_root / OUTPUT_DIR_NAME
    # One experiment's scope table has no `scope` column; the runner takes the
    # scope from the table's directory, files it there and names it.
    dir_scope = table_scope(data_path) if args.growth_data is not None else None
    if dir_scope is not None and not _has_scope_column(data_path):
        print_info(
            f"Analysing scope '{dir_scope}' (from the table's directory): written to "
            f"{out_root / dir_scope / OUTPUT_DIR_NAME}, its name in every file name"
        )

    console.rule(
        "[friendchip.stage]Growth Significance (Multi-Replicate)[/]",
        style="friendchip.stage",
    )

    def _cb(msg: str) -> None:
        print_info(msg)

    try:
        stats = run_from_paths(
            data_path,
            out_dir=out_dir,
            # Same fallback as `growth-model`: this command only ever reads a
            # study/base-dir aggregate, so it had no source for the type at all
            # and every one of its figures used the generic palette.
            expt_config=args.expt_config or _expt_config_in(data_path),
            metric=args.metric,
            alpha=args.alpha,
            progress_callback=_cb,
        )
    except FileNotFoundError as exc:
        print_error(str(exc))
        return 1
    except ValueError as exc:
        print_error(str(exc))
        return 1
    except Exception as exc:  # noqa: BLE001 - besteffort
        print_error(f"Growth significance (multi) failed: {exc}")
        return 1

    # Nothing to compare in any scope or split: a stated skip, exit 0, as
    # growth-model's "does not apply"; the reasons per scope follow.
    if stats.get("skipped"):
        print_warning(
            "Growth significance (multi) analysed nothing, no output written: "
            f"{stats.get('skipped_reason')}"
        )
    else:
        print_success(
            f"{stats['n_replicates']} replicate(s) × {stats['n_levels']} "
            f"{stats.get('axis') or 'Cm'} group(s) → "
            f"{len(stats['written'])} output(s) in "
            + (
                f"{Path(out_dir).parent}/<scope>/{Path(out_dir).name} for "
                f"{', '.join(stats['scopes'])}"
                if stats.get("scopes")
                else str(out_dir)
            )
        )
    # A member's declared exclusion, with its reason: left out of
    # every test here, and said so.
    for where, reason in sorted((stats.get("declared_excluded") or {}).items()):
        print_warning(f"Left out by declaration: {where} — {reason}")
    # An acquisition data_quality judged untrustworthy, and a metric
    # that does not apply to a scope: each said once per scope.
    for scope_name, scope_stats in (stats.get("scopes") or {}).items():
        dq_out = scope_stats.get("dq_untrustworthy_excluded") or []
        if dq_out:
            print_warning(
                f"[{scope_name}] left out, data_quality verdict 'not trustworthy': "
                + ", ".join(dq_out)
            )
        for skipped_metric, why in (scope_stats.get("metrics_skipped") or {}).items():
            print_info(f"[{scope_name}] {skipped_metric} not tested: {why}")
        # A scope or split a data verdict left with nothing to compare.
        if scope_stats.get("skipped") and not (
            scope_stats.get("metrics_skipped") or scope_stats.get("splits_skipped")
        ):
            print_warning(
                f"[{scope_name}] not analysed: {scope_stats.get('skipped_reason')}"
            )
        for split_name, why in (scope_stats.get("splits_skipped") or {}).items():
            print_warning(f"[{scope_name}] split '{split_name}' not analysed: {why}")
    return 0


def run_aggregate_command(args: argparse.Namespace) -> int:
    """`friendchip aggregate`: pool the growth tables of several experiments into one
    CSV.

    The experiments come from ``--base-dir``, ``--study`` or ``--roots``.

    Args:
        args: The parsed command line.

    Returns:
        0 when the table was written, 1 with the reason otherwise.
    """
    from friendchip.runners.growth_aggregate import aggregate

    base_dir = args.base_dir.expanduser().resolve() if args.base_dir else None
    study_dir = (
        args.study.expanduser().resolve() if getattr(args, "study", None) else None
    )
    roots = list(getattr(args, "roots", None) or [])
    if base_dir is None and study_dir is None and not roots:
        print_error("Pass one of --base-dir, --study or --roots.")
        return 1
    if base_dir is not None and not base_dir.is_dir():
        print_error(f"Base directory does not exist: {base_dir}")
        return 1
    if study_dir is not None and not study_dir.is_dir():
        print_error(f"Study directory does not exist: {study_dir}")
        return 1
    output = args.output.expanduser().resolve() if args.output else None
    if output is None and base_dir is None and study_dir is None:
        print_error("--roots needs --output: there is no directory to default to.")
        return 1

    console.rule("[friendchip.stage]Growth Aggregate[/]", style="friendchip.stage")

    def _cb(msg: str) -> None:
        print_info(msg)

    try:
        stats = aggregate(
            base_dir,
            output_path=output,
            progress_callback=_cb,
            roots=roots or None,
            study_dir=study_dir,
        )
    except FileNotFoundError as exc:
        print_error(str(exc))
        return 1
    except ValueError as exc:
        print_error(str(exc))
        return 1
    except Exception as exc:  # noqa: BLE001 - besteffort
        print_error(f"Aggregation failed: {exc}")
        return 1

    if stats["replicates_skipped"]:
        print_warning(
            f"Skipped {len(stats['replicates_skipped'])} replicate(s): "
            + ", ".join(stats["replicates_skipped"])
        )
    if stats["replicates_missing_cm"]:
        print_warning(
            "No cm_concentrations.csv for: "
            + ", ".join(stats["replicates_missing_cm"])
            + " — chloramphenicol_concentration will be absent for those replicates."
        )
    if stats.get("replicates_unanalysed"):
        # The loss, not just the survivors: a member with no growth_data.csv is
        # an experiment the aggregate does not yet speak for.
        print_warning(
            f"{len(stats['replicates_unanalysed'])} member experiment(s) not yet "
            "analysed (no growth_data.csv): "
            + ", ".join(stats["replicates_unanalysed"])
        )
    # The two losses of an undeclared split are warned like the
    # others, not left as info lines among the loading ones. A
    # member left out whole is named once, with its splits, not again below.
    stale_splits = stats.get("growth_stale_splits") or {}
    emptied = stats.get("replicates_without_declared_rows") or []
    for where in emptied:
        print_warning(
            f"{where} left out: every growth row is of a split splits.split_ranges "
            "does not declare (" + ", ".join(stale_splits.get(where, [])) + ")."
        )
    for where, labels in sorted(stale_splits.items()):
        if where in emptied:
            continue
        print_warning(
            f"{where}: growth rows of split(s) splits.split_ranges does not declare "
            "left out (an earlier run's): "
            + ", ".join(labels)
            + "; re-run growth_analysis there to rewrite the table without them."
        )

    for where, refused in sorted((stats.get("time_course_refused") or {}).items()):
        for folder, why in sorted(refused.items()):
            print_warning(f"{where}: {folder} not in the time course: {why} there.")

    members = stats.get("split_members") or {}
    for split, lacking in sorted((stats.get("splits_partial") or {}).items()):
        # Kept, not dropped: fewer replicates in that split only.
        print_warning(
            f"Split {split}: {len(members.get(split, []))} of "
            f"{len(members.get(split, [])) + len(lacking)} members (absent from "
            + ", ".join(lacking)
            + "); kept for the members that have it."
        )
    for where, reason in sorted((stats.get("declared_excluded") or {}).items()):
        print_warning(
            f"Declared excluded (flagged on its rows; left out of every level "
            f"statistic downstream): {where} — {reason}"
        )
    print_success(
        f"Aggregated {stats['replicates_loaded']}/{stats['replicates_found']} "
        f"replicate(s), {stats['rows']} rows → {stats['output_path']}"
    )
    return 0


def _study_sync_command(args: argparse.Namespace) -> int:
    from friendchip.study import sync_studies

    console.rule("[friendchip.stage]Study sync[/]", style="friendchip.stage")
    try:
        report = sync_studies(args.studies_root, args.instruments, apply=args.apply)
    except (OSError, ValueError) as exc:
        print_error(f"Study sync failed: {exc}")
        return 1

    # With a source unreadable, --apply writes nothing (study.sync_studies), so
    # "applied" would vouch for writes that did not happen: the lines below are
    # then what a complete sync would write, as in a dry run.
    if report.applied and report.sources_incomplete:
        mode = (
            "NOTHING WRITTEN — a source could not be listed; the report below is "
            "what a sync that can read every source will write"
        )
    elif report.applied:
        mode = "applied"
    else:
        mode = "DRY RUN — nothing written; add --apply"
    print_info(f"Studies root: {report.studies_root} ({mode})")
    for name in report.created:
        print_success(f"+ {name}: new study")
    for name in report.updated:
        print_info(f"~ {name}: updated")
    for name in report.unchanged:
        print_info(f"  {name}: unchanged")
    for _name, globs in sorted(report.includes_added.items()):
        for g in globs:
            print_info(f"    include  {g}")
    for g in report.corpus_includes_added:
        print_warning(
            f"    corpus study: include + {g} — rebuild its warehouse with "
            "`growth-database --study` (a data exclusion is yours to add)"
        )
    for _name, dirs in sorted(report.members_added.items()):
        for d in dirs:
            print_info(f"    member + {d}")
    for _name, dirs in sorted(report.members_removed.items()):
        for d in dirs:
            # Not removed from the registry — a directory that vanished from the
            # share is a question for a person. And when a source could not be
            # listed we cannot even say it vanished, so say THAT instead: an
            # unmounted share reported as a deletion is a worse answer than
            # "unknown".
            if report.sources_incomplete:
                print_warning(
                    f"    member NOT FOUND, and a source could not be read, so this "
                    f"is unconfirmed (kept in registry): {d}"
                )
            else:
                print_warning(
                    f"    member VANISHED since last sync (kept in registry): {d}"
                )
    for _name, by_dir in sorted(report.members_excluded.items()):
        for d, reason in sorted(by_dir.items()):
            # Left the snapshot because the registry excludes it, not because it
            # left the share — so never worded as a disappearance.
            print_info(f"    member now EXCLUDED ({reason}): {d}")
    for r in report.unreadable_roots:
        print_warning(
            f"    source could not be listed: {r} — no registry was written (no new "
            "study, no new include, member snapshots left untouched); re-run the "
            "sync once it is readable"
        )
    for name in report.reconciled_only:
        # Written by sync and asserted by the tests, but never printed — so a
        # study whose pair folder had gone was reconciled silently.
        print_info(
            f"    {name}: no pair directory on any instrument — reconciled from its "
            "own registry"
        )
    for name, by_axis in sorted(report.axis_disagreements.items()):
        detail = "; ".join(f"{ax}: {len(ds)}" for ax, ds in sorted(by_axis.items()))
        print_warning(
            f"    {name}: members bind DIFFERENT grouping factors ({detail}) — "
            "`aggregate` will refuse them; exclude one side with a reason, or split the study"
        )
    n = len(report.created) + len(report.updated) + len(report.unchanged)
    if n == 0:
        if report.sources_incomplete:
            print_error(
                "No pair directory found, and no instrument root could be listed — "
                "this says nothing about the share's contents. Check the mount."
            )
        else:
            print_warning(
                "No pair directory with an experiment found under the instrument roots."
            )
        return 1
    print_success(
        f"{n} stud{'y' if n == 1 else 'ies'}: {len(report.created)} created, "
        f"{len(report.updated)} updated, {len(report.unchanged)} unchanged"
    )
    if report.applied and report.sources_incomplete:
        # rc=1, so a script running `study sync --apply` can tell that no
        # registry was written; a dry run of the same share stays 0.
        print_error(
            "Nothing was written: a source could not be listed. Re-run the sync "
            "once it is readable."
        )
        return 1
    return 0


def _study_status_command(args: argparse.Namespace) -> int:
    from friendchip.study import study_status

    study_dir = args.study_dir.expanduser().resolve()
    console.rule(
        f"[friendchip.stage]Study {study_dir.name}[/]", style="friendchip.stage"
    )
    try:
        status = study_status(study_dir)
    except FileNotFoundError as exc:
        print_error(str(exc))
        return 1

    print_info(f"{status.name}: {len(status.members)} member(s)")
    for m in status.members:
        tag = (
            f"EXCLUDED — {m.excluded_reason}"
            if m.excluded_reason is not None
            else "analysed"
            if m.analysis_root
            else "not analysed"
        )
        line = f"  {m.date:<12} {m.microscope or '?':<18} {m.axis or '?':<8} {tag}"
        (print_warning if tag == "not analysed" else print_info)(line)
    if status.axis_disagreement:
        detail = "; ".join(
            f"{ax}: {len(ds)}" for ax, ds in sorted(status.axis_disagreement.items())
        )
        print_warning(
            f"Members bind different grouping factors ({detail}) — aggregate will refuse"
        )

    rc = 0
    unanalysed = {m.experiment_dir for m in status.not_analysed}
    for o in status.outputs:
        verdict = o.verdict
        line = f"{o.output}: {verdict.upper()}" + (
            f" (written {o.written[:19]})" if o.written else ""
        )
        if verdict == "current":
            print_success(line)
        elif verdict == "absent":
            print_info(line + " — not built yet")
        elif verdict == "unregistered":
            # Cannot judge, and says so: an output with no manifest is not "current".
            if o.recorded_elsewhere:
                # The sharper case: there IS an entry under this name, and it
                # describes a build written somewhere else. It cannot vouch for
                # the file sitting here, and quietly letting it was how an older
                # output came to read CURRENT.
                print_warning(
                    line + f" — the manifest entry under this name describes a build "
                    f"written to {o.recorded_elsewhere}, not this file; rebuild it "
                    "in the study directory"
                )
            else:
                print_warning(
                    line
                    + " — exists but no manifest records what it was built from; rebuild via --study"
                )
            rc = 1
        else:
            print_warning(line)
            rc = 1
            for d in o.stale_content:
                print_warning(f"    content changed: {d}")
            for d in o.stale_params:
                print_warning(f"    parameters changed: {d}")
            for d in o.stale_ingest:
                print_warning(f"    ingest settings changed: {d}")
            for d in o.missing:
                # Still a member, its whole chamber's table gone: no longer
                # analysed, as `unified_explore.py` says; dropped from the
                # registry or excluded: no longer a member.
                if d in unanalysed:
                    print_warning(f"    recorded but no longer analysed: {d}")
                else:
                    print_warning(f"    recorded but no longer a member: {d}")
            for d in o.new:
                print_warning(f"    analysed member not in the output: {d}")
            print_info(f"    {len(o.current)} member(s) unchanged")
    for a in status.analyses:
        line = f"{a.analysis}: {a.verdict.upper()}"
        if a.verdict == "current":
            print_success(line + " (made from the aggregate on disk)")
            continue
        rc = 1
        if a.verdict == "unregistered":
            print_warning(
                line + " — exists but no manifest records which aggregate it was "
                f"made from; re-run `friendchip {a.command}`"
            )
            continue
        print_warning(line + f" — re-run `friendchip {a.command}`")
        for metric in a.stale:
            print_warning(
                f"    made from another aggregate than the one here: {metric}"
            )
        for metric in a.unrecorded:
            print_warning(f"    no record of the aggregate it was made from: {metric}")
    if status.not_analysed:
        print_warning(
            f"{len(status.not_analysed)} member(s) not yet analysed — every output "
            "above speaks for the analysed members only"
        )
    return rc


def run_growth_database_command(args: argparse.Namespace) -> int:
    """`friendchip growth-database`: build the DuckDB database of several analysed
    experiments.

    It prints the tables and views made, and names every output it left out.

    Args:
        args: The parsed command line.

    Returns:
        0 when the database was built, 1 with the reason otherwise.
    """
    from friendchip.runners.growth_database import build_database

    console.rule("[friendchip.stage]Growth Database[/]", style="friendchip.stage")

    def _cb(msg: str) -> None:
        print_info(msg)

    out = args.out.expanduser().resolve() if args.out else None
    try:
        stats = build_database(
            roots=args.roots,
            out_path=out,
            registry=args.registry,
            progress_callback=_cb,
            study_dir=(
                args.study.expanduser().resolve()
                if getattr(args, "study", None)
                else None
            ),
        )
    except ImportError as exc:
        print_error(str(exc))
        return 1
    except FileNotFoundError as exc:
        print_error(str(exc))
        return 1
    except Exception as exc:  # noqa: BLE001 - boundary: CLI top-level
        print_error(f"Database build failed: {exc}")
        return 1

    if stats["duplicates_skipped"]:
        print_warning(
            f"Skipped {stats['duplicates_skipped']} duplicate experiment(s) "
            "(same physical path)."
        )
    # Said again here: as info lines among the ingesting ones a loss scrolls past.
    for where, why in sorted((stats.get("members_refused") or {}).items()):
        print_warning(f"{where} left out: {why} there.")
    for where, refused in sorted((stats.get("time_course_refused") or {}).items()):
        for folder, why in sorted(refused.items()):
            print_warning(f"{where}: {folder} not ingested: {why} there.")
    tables = ", ".join(f"{k}={v}" for k, v in sorted(stats["tables"].items()))
    print_info(f"Tables: {tables}")

    # A count of what WAS created cannot distinguish 5 of 7 from 7 of 7 — the same
    # shape as "N position(s) OK". Report the denominator, and separate a correct
    # SKIP (this experiment has no dose factor, so the dose view does not apply)
    # from a FAILURE, which is a defect that leaves the view absent from a
    # database the next line calls a success. Failures go to print_warning: they
    # used to arrive through `_cb` → print_info, so six of them once scrolled past
    # a build that shipped 1 view of 7 and exited cleanly.
    declared = stats.get("views_declared", len(stats["views"]))
    print_info(f"Views: {len(stats['views'])} of {declared}")
    if stats["views"]:
        print_info("  created: " + ", ".join(stats["views"]))
    for name, reason in sorted(stats.get("views_skipped", {}).items()):
        print_info(f"  skipped: {name} — {reason}")
    failed = stats.get("views_failed", {})
    if failed:
        print_warning(
            f"{len(failed)} view(s) FAILED to build and are absent from the "
            "database: " + "; ".join(f"{n} ({r})" for n, r in sorted(failed.items()))
        )

    # The reader for what was just written. The warehouse held every analysis the
    # study ran and NOTHING opened it — `unified_explore.py` reads the growth-rate
    # CSV only, so 13 of the 20 tables here were invisible to anyone who did not
    # write SQL by hand. Installed beside the database, so "." resolves to the
    # study root on any machine that mounts the share.
    try:
        dest = install_notebook("study_explore.py", Path(stats["output_path"]).parent)
        print_info(
            f"Study explorer ready: {dest.name} — "
            f"marimo edit --sandbox {dest.name} (editable) / "
            f"marimo run --sandbox {dest.name} (app view)"
        )
    except Exception as exc:  # noqa: BLE001 - besteffort
        print_warning(f"Could not install the study explorer notebook: {exc}")

    # rc stays 0 even with a failed view, matching the decided "a best-effort
    # partial run keeps rc=0" rule: the database is
    # written and usable, and the reporting above is what makes the gap visible.
    print_success(
        f"Built database from {stats['experiments_ingested']} experiment(s) "
        f"→ {stats['output_path']}"
    )
    return 0


def run_explore_command(args: argparse.Namespace) -> int:
    """`friendchip explore`: put the notebook of one experiment in its folder and print
    the commands that open it.

    Args:
        args: The parsed command line.

    Returns:
        0 when the notebook was installed, 1 with the reason otherwise.
    """
    path = _config_path(args.config)
    config = load_config(path) if path.exists() else {}
    source_dir = _source_dir_from_config(config)
    if args.source_dir is not None:
        source_dir = args.source_dir.expanduser().resolve()
    if source_dir is None:
        print_error("source_directory not found. Pass --config or --source-dir.")
        return 1

    try:
        dest = install_notebook("explore.py", source_dir)
    except Exception as exc:  # noqa: BLE001 - besteffort
        print_error(f"Could not copy notebook template: {exc}")
        return 1

    print_success(f"Notebook installed: {dest}")
    print_info("Launch commands:")
    # Over SSH bind 0.0.0.0 so the notebook is reachable without a `ssh -L`
    # port-forward — mirrors the config webapp's SSH-aware bind (is_ssh_session()).
    host_flag = " --host 0.0.0.0" if is_ssh_session() else ""
    # marimo is NOT a FriendChip dependency — it is expected as a global tool
    # (`uv tool install marimo`). The template carries PEP 723 inline metadata, so
    # `--sandbox` lets uv build the notebook's own env. Without it the notebook opens
    # in any marimo, whose editor offers to install what is missing.
    # No `-- --experiment <path>` needed: the template defaults to mo.notebook_dir(), and it
    # was just copied into the experiment directory, so it self-locates. Pass --experiment
    # only to point one notebook at a *different* experiment.
    print_info(f"  marimo edit --sandbox{host_flag} '{dest}'   # interactive")
    print_info(f"  marimo run --sandbox{host_flag}  '{dest}'   # read-only")
    if is_ssh_session():
        print_info(
            f"  SSH session — '--host 0.0.0.0' binds all interfaces; open the token URL marimo "
            f"prints at http://{ssh_server_host()}:<port> (no `ssh -L` needed)."
        )
    return 0


def _configured_backend(config_arg: Path | None) -> str | None:
    """Read ``notifications.backend`` from the config, or None if unreadable.

    ``notify discover`` has to know the backend before it does anything, but it
    must still work for someone who has not made a config yet — so an absent or
    unreadable file is None ("assume Telegram, carry on") rather than an error.
    """
    if config_arg is None:
        return None
    try:
        path = _config_path(config_arg)
        if not path.exists():
            return None
        from friendchip.notify import resolve_backend

        config = load_config(path)
        notif = config.get("notifications") or {}
        return resolve_backend(notif)
    except Exception:  # noqa: BLE001 - besteffort
        return None


def _array_summary_result(summary: Any) -> StageResult:
    """Render an :class:`~friendchip.slurm.ArraySummary` as a StageResult.

    Losses are named by their SLURM state (``OUT_OF_MEMORY`` and ``TIMEOUT`` ask
    for different fixes) rather than pooled under "failed", and ``n_ok`` is
    counted per task rather than derived as ``total - failures`` — a summary that
    subtracts reports a stage as fine whenever the loss list is what went missing.
    """
    stage = f"{summary.stage} (array {summary.job_id})"
    if summary.error:
        # A failure to MEASURE is not a stage verdict. Saying "0 tasks, all fine"
        # would be the status-record lie; say the measurement did not happen.
        return StageResult(
            stage,
            1,
            f"Could not read the outcome of array {summary.job_id}: {summary.error}. "
            "The stage's own logs are the only record; nothing here is a verdict "
            "on whether it worked.",
            {"array_job": summary.job_id, "measured": False},
        )
    losses = summary.failures
    states = summary.states()
    detail = ", ".join(f"{state} x{n}" for state, n in states.items())
    if not losses:
        message = f"{summary.stage}: {summary.n_ok}/{summary.n_total} task(s) OK."
        code = 0
    else:
        named = ", ".join(f"task {t.task_id} {t.state}" for t in losses[:10])
        if len(losses) > 10:
            named += f", and {len(losses) - 10} more"
        message = (
            f"{summary.stage}: {summary.n_ok}/{summary.n_total} task(s) OK, "
            f"{len(losses)} did not complete — {named}."
        )
        code = 1
    return StageResult(
        stage,
        code,
        message,
        {
            "array_job": summary.job_id,
            "measured": True,
            "n_ok": summary.n_ok,
            "n_total": summary.n_total,
            "states": states,
            "states_summary": detail,
            "failed_tasks": [
                {
                    "task": t.task_id,
                    "state": t.state,
                    "elapsed": t.elapsed,
                    "exit_code": t.exit_code,
                }
                for t in losses
            ],
        },
    )


#: Update envelopes that wrap a Chat inside a *message-like* object, so the chat
#: is one level down (``update.message.chat``).
_MESSAGE_ENVELOPES = (
    "message",
    "edited_message",
    "channel_post",
    "edited_channel_post",
)
#: Envelopes that carry the Chat DIRECTLY (``update.my_chat_member.chat``). The
#: distinction is the whole bug: `my_chat_member` was listed with the message
#: envelopes and then had `.get("chat")` applied twice, so it always resolved to
#: nothing — and that is the onboarding event, the one that fires when the bot is
#: ADDED to a group, which is exactly when a user runs `notify discover`.
#: https://core.telegram.org/bots/api#chatmemberupdated
_CHAT_ENVELOPES = ("my_chat_member", "chat_member")


def _chat_from_update(update: Mapping[str, Any]) -> dict[str, Any]:
    """The Chat object in one getUpdates entry, whichever envelope carries it."""
    for key in _MESSAGE_ENVELOPES:
        envelope = update.get(key)
        if isinstance(envelope, Mapping):
            chat = envelope.get("chat")
            if isinstance(chat, Mapping):
                return dict(chat)
    for key in _CHAT_ENVELOPES:
        envelope = update.get(key)
        if isinstance(envelope, Mapping):
            chat = envelope.get("chat")
            if isinstance(chat, Mapping):
                return dict(chat)
    return {}


def run_notify_command(args: argparse.Namespace) -> int:
    """`friendchip notify`: find a Telegram chat id, send a test message, or report a
    finished cluster array.

    Args:
        args: The parsed command line.

    Returns:
        0 when the subcommand did its work, 1 otherwise.
    """
    subcommand = args.notify_subcommand

    if subcommand == "discover":
        # `discover` polls Telegram's getUpdates for a chat id. Neither a Discord
        # webhook nor an SMTP relay has such a thing — the URL and the recipient
        # list *are* the destination — so under any other backend this must SAY
        # it does not apply. Succeeding while doing nothing
        # is the failure mode: the user reads "no updates found" as "my setup is
        # wrong" and goes hunting for a chat id that does not exist.
        backend = _configured_backend(getattr(args, "config", None))
        if backend not in ("telegram", None):
            print_warning(
                f"`notify discover` only applies to the Telegram backend; "
                f"notifications.backend is {backend!r}."
            )
            if backend == "discord":
                print_info(
                    "Discord needs no discovery. Create a webhook (right-click a "
                    "channel → Integrations → New Webhook → Copy Webhook URL) and set "
                    "FRIENDCHIP_DISCORD_WEBHOOK. A FORUM channel gives one thread per "
                    "experiment."
                )
            if backend == "email":
                print_info(
                    "Email needs no discovery step: notifications.email_to is the "
                    "destination. Set notifications.smtp_host, email_from and "
                    "email_to, then run `friendchip notify test`. Credentials, if "
                    "the relay wants any, come from "
                    f"${DEFAULT_USER_ENV} / ${DEFAULT_PASSWORD_ENV}."
                )
            return 0
        token_env = DEFAULT_TOKEN_ENV
        token = os.environ.get(token_env, "").strip()
        if not token:
            print_error(
                f"Bot token not found. Set the {token_env} environment variable to your "
                "bot API token, then retry."
            )
            print_info("Example: export FRIENDCHIP_TELEGRAM_TOKEN=<your-token>")
            return 1
        try:
            response = fetch_telegram_updates(token)
        except Exception as exc:  # noqa: BLE001 - besteffort
            print_error(f"Failed to fetch Telegram updates: {exc}")
            return 1
        updates = response.get("result", [])
        if not updates:
            print_info(
                "No updates found. Send any message to your bot in Telegram, then retry."
            )
            return 0
        seen: set[int] = set()
        for update in updates:
            chat = _chat_from_update(update)
            chat_id = chat.get("id")
            if chat_id is None:
                continue
            if chat_id in seen:
                continue
            seen.add(chat_id)
            chat_type = chat.get("type", "")
            chat_name = (
                chat.get("username")
                or chat.get("title")
                or chat.get("first_name")
                or ""
            )
            print_info(f"Chat ID: {chat_id}  type={chat_type}  name={chat_name!r}")
        if not seen:
            print_info(
                "No chat IDs found in recent updates. "
                "Send a message to your bot in Telegram, then retry."
            )
        return 0

    if subcommand == "test":
        path = _config_path(args.config)
        if not path.exists():
            print_error(f"Config not found: {path}")
            return 1
        config = load_config(path)
        result = StageResult(
            "test", 0, "FriendChip notification test — pipeline is ready."
        )
        notify_stage_result(config, result)
        active = active_backends(config)
        if not active:
            backend, _is_enabled = backend_enabled(config)
            if backend == "none":
                print_warning(
                    "Notifications are off (no service selected). "
                    "Pick telegram, discord and/or email to enable them."
                )
            else:
                print_warning(
                    f"{backend.capitalize()} notifications are disabled. "
                    f"Set notifications.{backend}_enabled=true in config to enable."
                )
            return 0
        # A backend that is enabled but not configured sends nothing, and
        # notify_stage_result never raises. Report the missing credentials per backend,
        # or the command would print "sent" for a dropped message. An SMTP username with
        # no password does not stop the send: the mail goes without a login, and the
        # line says so. That case does not set the exit code. The live check below asks
        # the relay, and the command exits on its answer
        # (user decision 2026-11-23).
        reasons = missing_credentials_reasons(config)
        without_login = backends_sending_without_login(config)
        cannot_send = any(name not in without_login for name in reasons)
        for name in active:
            if name in without_login:
                print_warning(
                    f"Test notification sent via {name} without a login: "
                    f"{reasons[name]}. A relay that requires a login refuses it"
                    + (
                        "."
                        if cannot_send
                        else "; the live check below is this relay's answer."
                    )
                )
            elif name in reasons:
                print_warning(
                    f"{name.capitalize()} notifications are enabled but not "
                    f"configured: {reasons[name]}. Nothing was sent through it."
                )
            else:
                print_success(f"Test notification sent via {name}.")
        if cannot_send:
            return 1

        # The half a mock cannot cover. Sending is not evidence: the send path
        # never raises, so "sent" above means "we handed it to the backend", and
        # the Discord backend once passed 41 unit tests and the full suite while
        # failing 100% of real requests (Cloudflare 403s a default library
        # User-Agent before the API sees it). These probes assert on what the
        # RESPONSE says.
        probe_failed = False
        probes = probe_backends(config)
        for name, result in probes.items():
            if result.skipped:
                print_info(f"{name}: live check skipped — {result.skipped}")
                continue
            for check in result.checks:
                line = f"{name}: {check.name}"
                if check.detail:
                    line += f" — {check.detail}"
                if check.ok:
                    print_success(line)
                elif check.advisory:
                    # Worth saying, not a fault — see ProbeCheck.advisory. A check
                    # that cries wolf is how the real one gets waved away.
                    print_warning(line)
                else:
                    print_error(line)
            if not result.ok:
                probe_failed = True
        if "email" in active and ("email" not in probes or probes["email"].ok):
            # Not after a failed email check: the relay refused, and its reply
            # is printed above.
            # The one backend where "sent" and "delivered" genuinely differ. The
            # relay's 250 acknowledges SUBMISSION; an SPF/DMARC mismatch is
            # applied at the receiving end, silently, with no bounce. Saying
            # "sent" and stopping is how that failure stays invisible for weeks.
            print_warning(
                "The relay accepted the message, which is not proof of delivery. "
                "Check the mailbox and its spam folder. If it is not there, use a "
                "From address that the relay may send for (SPF/DMARC)."
            )
        return 1 if probe_failed else 0

    if subcommand == "array-summary":
        # ONE message per SLURM array stage, sent by the `afterany` reporter job:
        # `notify_stage_result` fires per TASK, and no task knows its siblings' outcomes.
        # Outcome comes from `sacct`, not `.friendchip/reports/` — an OOM-killed task
        # writes no report but still has an accounting row.
        from friendchip.slurm import summarise_array_job

        path = _config_path(args.config)
        if not path.exists():
            print_error(f"Config not found: {path}")
            return 1
        config = load_config(path)
        summary = summarise_array_job(args.stage, args.job_id)
        result = _array_summary_result(summary)
        notify_stage_result(config, result)
        if result.return_code == 0:
            print_success(result.message)
        else:
            print_error(result.message)
        # The reporter's own exit code reports whether the SUMMARY was produced,
        # not whether the stage passed — a reporter that exits 1 because the
        # stage failed would look like a broken reporter in squeue, and the
        # failure is already in the message it just sent.
        return 0 if not summary.error else 1

    print_error(f"Unknown notify subcommand: {subcommand!r}")
    return 1


def _add_config_arg(
    parser: argparse.ArgumentParser,
    *,
    default: Path | None = None,
    help: str = "The experiment's friendchip_config.json.",
) -> None:
    """Add the standard ``--config`` argument shared by most subparsers.

    Most subparsers default to ``None`` (resolved later); validate/plan/slurm/notify
    default to ``Path(DEFAULT_CONFIG_FILENAME)``.
    """
    parser.add_argument("--config", type=Path, default=default, help=help)


#: One string for every stage command and `reanalyse`, so they cannot drift. Every
#: stage that resumes honours it (the eight that did not were fixed).
_FORCE_HELP = (
    "Redo every job, ignoring existing output. Resumable stages: bio2tiff, "
    "segmentation, tracking, lineage, optical_flow, data_quality, growth_analysis, "
    "growth_time_analysis, growth_radius_analysis, growth_depth_analysis, "
    "growth_significance, single_cell_analysis, interaction_model, "
    "lineage_selection, growth_movies, growth_radius_movies."
)


def _version_lines() -> list[str]:
    """What ``friendchip --version`` prints: the installed version, then the
    latest release, asked of GitHub only when the per-user cache is older than a
    day and waited on for at most the check's timeout."""
    from friendchip import __version__, update_check

    lines = [f"friendchip {__version__}"]
    reason = update_check.disabled_reason()
    if reason is not None:
        return [*lines, f"update check off ({reason})"]
    release = update_check.latest_release_waiting()
    if release is None:
        lines.append(
            "latest release: unknown (GitHub could not be reached, or no release "
            "is published yet)"
        )
    elif update_check.is_newer(release.version, __version__):
        lines.append(update_check.notice_line(release))
    else:
        lines.append(f"latest release: {release.version}; this install is up to date")
    return lines


class _VersionAction(argparse.Action):
    """``--version``: print :func:`_version_lines` and exit 0."""

    def __init__(self, option_strings: list[str], dest: str, **kwargs: Any) -> None:
        super().__init__(option_strings, dest, nargs=0, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None) -> None:
        for line in _version_lines():
            print(line)
        parser.exit(0)


#: One line per stage for the top-level help, in plain words.
STAGE_SUMMARIES: dict[str, str] = {
    "bio2tiff": "export a .lif or .nd2 recording, or imported TIFFs, frame by frame",
    "denoising": "denoise frames before segmentation (optional)",
    "segmentation": "outline every cell (Omnipose)",
    "tracking": "follow each cell from frame to frame",
    "lineage": "rebuild lineages and measure every cell",
    "proximity": "partner and own-strain density around each cell",
    "growth_analysis": "the growth rate of every cell",
    "data_quality": "check the tables against the masks; a montage to look at",
    "growth_time_analysis": "growth over time",
    "growth_radius_analysis": "growth against partner density, by distance",
    "growth_depth_analysis": "growth against depth in the chamber",
    "growth_significance": "statistics across the levels of your sample sheet",
    "single_cell_analysis": "division, size and filamentation, cell by cell",
    "interaction_model": "the length scale of the interaction between strains",
    "lineage_selection": "selection measured on lineages",
    "growth_movies": "movies coloured by growth rate",
    "growth_radius_movies": "movies of the interface between strains",
    "growth_model": "dose-response fit",
    "optical_flow": "optical-flow fields (optional, off by default)",
    "accessory_masks": "the masks optical flow reads (optional)",
    "growth_of": "growth from optical flow (optional)",
}

#: The top-level help's other groups: (heading, ((command, summary), ...)). With
#: the stage groups `_command_groups` adds, every command `build_parser` registers
#: is listed exactly once; an alias (``segment``, ``track``) is not
#: (``TopLevelHelpListsEveryCommandTests``).
OTHER_COMMAND_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "Set up and check an experiment",
        (
            ("configure", "open the webapp to set up an experiment's config"),
            ("import-tiffs", "start from TIFFs when the .lif or .nd2 file is gone"),
            ("status", "what each stage did, and what looks wrong"),
            ("plan", "the stages in running order, and what a re-run would redo"),
            ("validate", "check a config"),
            ("migrate", "add config keys introduced since the experiment was set up"),
            ("montage-review", "look at data_quality's montage and record it"),
            ("cleanup", "remove what a killed run left behind"),
            ("explore", "install the notebook that reads one experiment's results"),
        ),
    ),
    (
        "Run many stages or experiments",
        (
            ("reanalyse", "rerun every analysis stage after lineage"),
            ("batch", "one stage, or the whole pipeline, over many experiments"),
            ("verify", "re-check a stage's outputs without rerunning it"),
            ("generate-slurm", "scripts to run the pipeline on a SLURM cluster"),
        ),
    ),
    (
        "Across experiments",
        (
            ("study", "the experiments that belong together"),
            ("aggregate", "pool growth rates across experiments"),
            ("growth-database", "a DuckDB database of many experiments"),
            ("growth-significance-multi", "statistics across replicates"),
            ("growth-model", "dose-response fit across replicates"),
        ),
    ),
    (
        "Movies, notifications and this install",
        (
            ("movies", "timelapse movies of the raw channels"),
            ("single-track-movie", "a movie of one tracked cell"),
            ("notify", "set up and test notifications"),
            ("describe", "stages, commands and settings, as JSON"),
            ("completion", "a shell completion script"),
            ("self-update", "move this install to the latest release"),
        ),
    ),
)


def _command_groups() -> tuple[tuple[str, tuple[tuple[str, str], ...]], ...]:
    """Every group of the top-level help, the stages placed by pipeline order."""
    analyses = tuple(stage for _env, stage in GROWTH_ANALYSIS_STAGE_ORDER)
    optional = tuple(name for name in STAGES if name in SWITCHED_STAGES)
    processing = tuple(
        name for name in STAGES if name not in analyses and name not in optional
    )

    def rows(names: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        return tuple((name, STAGE_SUMMARIES.get(name, "")) for name in names)

    first, *rest = OTHER_COMMAND_GROUPS
    return (
        first,
        ("Processing stages, in order", rows(processing)),
        ("Analysis stages, in the order reanalyse runs them", rows(analyses)),
        ("Optical flow (optional)", rows(optional)),
        *rest,
    )


def _top_level_help() -> str:
    """The grouped command list shown under ``friendchip --help``."""
    width = max(len(name) for _h, rows in _command_groups() for name, _s in rows)
    blocks = []
    for heading, rows in _command_groups():
        lines = [f"{heading}:"]
        lines += [f"  {name:<{width}}  {summary}" for name, summary in rows]
        blocks.append("\n".join(lines))
    return (
        "\n\n".join(blocks)
        + "\n\nRun `friendchip <command> --help` for a command's options."
    )


def build_parser() -> argparse.ArgumentParser:
    """The command-line parser of `friendchip`, with every command and flag."""
    from friendchip.io.splits import VERIFICATIONS_DIR_NAME

    parser = argparse.ArgumentParser(
        prog="friendchip",
        usage="friendchip [-h] [--version] <command> [<args>]",
        description=(
            "FriendChip: from a microfluidic timelapse to single-cell growth rates."
        ),
        epilog=_top_level_help(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version",
        action=_VersionAction,
        default=argparse.SUPPRESS,
        help="Print the installed version and the latest release, then exit.",
    )
    # The grouped list in the epilog replaces argparse's one-line dump of every name.
    sub = parser.add_subparsers(
        dest="command", required=True, metavar="<command>", help=argparse.SUPPRESS
    )

    p_configure = sub.add_parser(
        "configure", help=("Open the webapp to set up an experiment's config")
    )
    _add_config_arg(p_configure)
    p_configure.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="The experiment directory. Its friendchip_config.json is created if it has none.",
    )
    p_configure.add_argument(
        "--template",
        type=Path,
        default=None,
        help=(
            "Start a new config with another experiment's settings; positions, "
            "channels and pixel size come from this experiment's file. Needs "
            "--source-dir, with no config there."
        ),
    )
    p_configure.add_argument(
        "--init-only",
        action="store_true",
        help=(
            "Write the config and exit without opening the webapp. Needs --source-dir."
        ),
    )
    p_configure.set_defaults(func=configure)

    p_import = sub.add_parser(
        "import-tiffs",
        help="Bring a folder of TIFFs into an experiment, then export them like a raw recording.",
        description=(
            "Set an experiment up from a folder of TIFFs and run the bio2tiff export. "
            "The TIFFs are copied, never changed. Start with --dry-run. Without "
            "--pattern it prints the patterns that fit."
        ),
    )
    _add_config_arg(p_import)
    p_import.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="The experiment directory to set up.",
    )
    p_import.add_argument(
        "--from",
        dest="folder",
        type=Path,
        required=True,
        metavar="FOLDER",
        help="The folder holding the TIFFs, subfolders included.",
    )
    p_import.add_argument(
        "--pattern",
        default=None,
        help=(
            'File name pattern, e.g. "{pos}/{channel}/t{frame}.tif". Parts: '
            "{pos}, {channel}, {frame}, {z}, {any} (ignored text). Leave "
            "{frame} out for whole-timelapse files."
        ),
    )
    p_import.add_argument(
        "--channel",
        action="append",
        metavar="RAW=NAME",
        help="What a channel in the names is, e.g. --channel w1=Phase. Repeat per channel.",
    )
    p_import.add_argument(
        "--leave-out",
        action="append",
        metavar="NAME",
        help="A position (Pos03) or a channel (as in the names) to leave out. Repeat, or separate with commas.",
    )
    p_import.add_argument(
        "--pixel-size-um",
        type=float,
        default=None,
        help="Micrometres per pixel. Needed unless the files say it.",
    )
    p_import.add_argument(
        "--interval-min",
        type=float,
        default=None,
        help="Minutes between two frames. Needed unless the files say it.",
    )
    p_import.add_argument(
        "--name",
        default=None,
        help="What the exported files are called after; default: the folder's name.",
    )
    p_import.add_argument(
        "--dry-run", action="store_true", help="Print the mapping and write nothing."
    )
    p_import.add_argument(
        "--json", action="store_true", help="With --dry-run: the mapping as JSON."
    )
    p_import.add_argument(
        "--force",
        action="store_true",
        help="Export every image again, for an image changed under the same name.",
    )
    p_import.set_defaults(func=_import_tiffs_command)

    p_cleanup = sub.add_parser(
        "cleanup",
        help=("Remove the temporary files a killed run left behind (never a process)"),
    )
    p_cleanup.add_argument(
        "--apply",
        action="store_true",
        help=(
            "Delete what is found (default: list only). With --config, what it "
            "finds is listed, never removed, while a live run holds this config."
        ),
    )
    p_cleanup.add_argument(
        "--config",
        dest="config",
        help=(
            "Also sweep this experiment: mask, TIFF and denoised folders of "
            "no-strain channels, macOS junk, orphaned temp files, superseded "
            "tracking folders and stale split cuts."
        ),
    )
    p_cleanup.add_argument(
        "--outlines",
        action="store_true",
        help=(
            "With --config: also sweep the <stem>_cp_outlines.tif files an "
            "earlier version wrote beside each mask. One with no mask beside "
            "it is kept."
        ),
    )
    p_cleanup.set_defaults(
        func=lambda a: run_cleanup_command(
            apply=bool(a.apply),
            config_path=getattr(a, "config", None),
            outlines=bool(a.outlines),
        )
    )

    p_batch = sub.add_parser(
        "batch",
        help=(
            "Run one stage, or the whole pipeline, over a list of "
            "experiments, one at a time. Refuses to start inside a SLURM "
            "array task."
        ),
    )
    p_batch.add_argument(
        "what",
        help=(
            "A stage name or alias, `movies`, or `pipeline` (the "
            "run_pipeline.sh order)."
        ),
    )
    p_batch.add_argument(
        "--list",
        required=True,
        type=Path,
        help="Text file: one experiment directory per line, or `<label>\\t<path>`; # comments.",
    )
    p_batch.add_argument(
        "--log", type=Path, default=None, help="Append the batch log to this file."
    )
    p_batch.add_argument(
        "--retries",
        type=int,
        default=1,
        help=("Times to re-run a stage that did not end ok or partial (default 1)."),
    )
    p_batch.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Go on to the next experiment after a failure instead of stopping (default: stop).",
    )
    p_batch.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Run nothing: print the command each stage would run, and what "
            "would be skipped."
        ),
    )
    p_batch.add_argument(
        "--rerun-ok",
        action="store_true",
        help="Re-run stages whose report already says ok (default: skip them).",
    )
    p_batch.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="pixi.toml to run stages through (default: this checkout's).",
    )
    p_batch.add_argument(
        "--skip-movies",
        action="store_true",
        help=(
            "`pipeline` only: leave out growth_movies and "
            "growth_radius_movies, the slowest stages. Render them later "
            "with `batch growth_movies` and `batch growth_radius_movies`."
        ),
    )
    p_batch.add_argument(
        "--study-sync",
        type=Path,
        default=None,
        metavar="STUDIES_ROOT",
        help=(
            "After the last experiment, run `study sync --apply` under this "
            "root and rebuild the out-of-date outputs of every study that "
            "holds a finished experiment."
        ),
    )
    p_batch.add_argument(
        "--study-instruments",
        type=str,
        nargs="+",
        action="extend",
        default=None,
        help=(
            "Instrument roots for that sync (globs allowed, repeatable). "
            "Default: those the registries under --study-sync name."
        ),
    )
    p_batch.set_defaults(func=_batch_command)

    p_status = sub.add_parser(
        "status",
        help="Show what each stage's report says happened, and flag what looks wrong",
    )
    _add_config_arg(p_status, default=Path(DEFAULT_CONFIG_FILENAME))
    p_status.add_argument(
        "--all",
        action="store_true",
        help="Include stages that have never run (hidden by default)",
    )
    p_status.add_argument(
        "--json",
        action="store_true",
        help=("Print the verdicts of every stage as JSON; same exit code."),
    )
    p_status.set_defaults(func=status)

    from friendchip.io.montage_review import REVIEW_GUIDE, VERDICT_MEANINGS

    p_montage_review = sub.add_parser(
        "montage-review",
        help=(
            "List data_quality's montage strips, write the verdict sheet, "
            "or record your verdicts"
        ),
        description=(
            "Look at the cells with the most extreme growth rates and say whether "
            "each is real.\n\n"
            + REVIEW_GUIDE
            + "\n\nVerdicts:\n"
            + "\n".join(f"  {v:<9} {m}" for v, m in VERDICT_MEANINGS.items())
            + "\n\nSteps: list the strips (no flag), --sheet, open each strip and "
            "fill the sheet's verdict column, --record."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_config_arg(p_montage_review, default=Path(DEFAULT_CONFIG_FILENAME))
    review_mode = p_montage_review.add_mutually_exclusive_group()
    review_mode.add_argument(
        "--sheet",
        action="store_true",
        help="Write montage_review.csv beside the montage: one row per strip, verdict blank",
    )
    review_mode.add_argument(
        "--record",
        action="store_true",
        help=(
            "Record the filled sheet (every strip: artefact / real / unsure) as "
            "_montage_review.json"
        ),
    )
    p_montage_review.add_argument(
        "--from",
        dest="from_sheet",
        type=Path,
        default=None,
        help="With --record: the sheet to read (default: montage_review.csv beside the montage)",
    )
    p_montage_review.add_argument(
        "--reviewer",
        default=None,
        help="With --record: who looked (default: your login name)",
    )
    p_montage_review.add_argument(
        "--overwrite",
        action="store_true",
        help="With --sheet: replace a sheet that already holds verdicts",
    )
    p_montage_review.add_argument(
        "--json",
        action="store_true",
        help="Print the review state and the strips as JSON",
    )
    p_montage_review.set_defaults(func=montage_review_command)

    p_describe = sub.add_parser(
        "describe",
        help=(
            "List the stages, commands, config keys with their defaults, "
            "and output folders"
        ),
    )
    p_describe.add_argument(
        "--json",
        action="store_true",
        help="Print the description as JSON (the only format today)",
    )
    p_describe.set_defaults(func=describe_command)

    p_completion = sub.add_parser(
        "completion",
        help="Print a shell completion script for friendchip (and pixi run friendchip)",
    )
    from friendchip.cli.completion import SHELLS

    p_completion.add_argument(
        "shell",
        choices=SHELLS,
        help="The shell to complete in: source the output from ~/.zshrc or ~/.bashrc",
    )
    p_completion.set_defaults(func=completion_command)

    p_validate = sub.add_parser("validate", help=("Check a config"))
    _add_config_arg(p_validate, default=Path(DEFAULT_CONFIG_FILENAME))
    p_validate.add_argument(
        "--stage",
        **_STAGE_CHOICE,
        default=None,
        help="Check only this stage's settings (default: every stage).",
    )
    p_validate.set_defaults(func=validate)

    p_migrate = sub.add_parser(
        "migrate",
        help="Add config keys introduced since this experiment was set up, "
        "and refresh run_pipeline.sh",
    )
    _add_config_arg(p_migrate, default=Path(DEFAULT_CONFIG_FILENAME))
    p_migrate.set_defaults(func=migrate)

    p_plan = sub.add_parser(
        "plan",
        help=("Print the stages in running order, and what a re-run would redo"),
    )
    _add_config_arg(p_plan, default=Path(DEFAULT_CONFIG_FILENAME))
    p_plan.add_argument(
        "--stage",
        **_STAGE_CHOICE,
        default=None,
        help="Plan only this stage (default: every stage).",
    )
    p_plan.add_argument(
        "--force",
        action="store_true",
        help=("Count as `--force` would run: every resumable job is REDO."),
    )
    p_plan.add_argument(
        "--no-count",
        action="store_true",
        help=(
            "Leave out the SKIP/REDO counts, which can take minutes on a network share."
        ),
    )
    p_plan.add_argument(
        "--count-all",
        action="store_true",
        help=(
            "Also count the stages that must read the raw files for it "
            "(bio2tiff, and growth_analysis without "
            "Tiff/_frame_times.json). This can take a minute or more."
        ),
    )
    p_plan.set_defaults(func=print_plan)

    def _add_stage_flags(
        stage_parser: argparse.ArgumentParser, stage_name: str
    ) -> None:
        # One flag set for a stage command and its alias (the aliases had
        # lost --positions and --progress, which the shared-flags page promises).
        _add_config_arg(stage_parser)
        stage_parser.add_argument(
            "--source-dir",
            type=Path,
            default=None,
            help="The experiment directory, in place of --config.",
        )
        stage_parser.add_argument(
            "--interactive",
            action="store_true",
            help="Open the webapp when the config is incomplete, then run.",
        )
        stage_parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print the stage's plan as JSON and run nothing.",
        )
        stage_parser.add_argument(
            "--print-plan", action="store_true", help="The same as --dry-run."
        )
        stage_parser.add_argument(
            "--test",
            action="store_true",
            help=(
                "Reduced run: a few positions and frames, written "
                + (
                    "in place beside the masks."
                    if stage_name == "accessory_masks"
                    else f"under {VERIFICATIONS_DIR_NAME}/."
                )
            ),
        )
        stage_parser.add_argument("--force", action="store_true", help=_FORCE_HELP)
        selector = STAGES[stage_name].positions_selected_by
        stage_parser.add_argument(
            "--positions",
            default=None,
            help=(
                f"Refused: this stage processes the positions {selector} selects "
                "(the webapp's Bio2TIFF tab)."
                if selector
                else "Comma-separated position names to process, e.g. Pos01,Pos02. "
                "Overrides config for this run only (not saved)."
            ),
        )
        stage_parser.add_argument(
            "--progress",
            choices=("auto", "on", "off"),
            default=None,
            help=(
                "Live progress display: auto (only on a real terminal; the "
                "default), on or off. Also FRIENDCHIP_PROGRESS."
            ),
        )
        stage_parser.set_defaults(func=run_stage_command, stage=stage_name)

    for stage_name in STAGES:
        _add_stage_flags(
            sub.add_parser(stage_name, help=f"Stage: {STAGE_SUMMARIES[stage_name]}"),
            stage_name,
        )

    for alias, stage_name in ALIASES.items():
        _add_stage_flags(
            sub.add_parser(alias, help=f"Alias for {stage_name}"), stage_name
        )

    p_reanalyse = sub.add_parser(
        "reanalyse",
        help=(
            "Rerun every analysis stage after lineage: "
            + ", ".join(GROWTH_ANALYSIS_STAGES)
        ),
    )
    _add_config_arg(p_reanalyse)
    p_reanalyse.add_argument(
        "--test",
        action="store_true",
        help=f"Reduced run of every stage, written under {VERIFICATIONS_DIR_NAME}/.",
    )
    p_reanalyse.add_argument("--force", action="store_true", help=_FORCE_HELP)
    p_reanalyse.add_argument(
        "--skip-movies",
        action="store_true",
        help=(
            "Skip growth_movies and growth_radius_movies, the slowest "
            "stages. Tables and figures are still redone."
        ),
    )
    p_reanalyse.add_argument(
        "--progress",
        choices=("auto", "on", "off"),
        default=None,
        help=(
            "Live progress display: auto (only on a real terminal; the "
            "default), on or off. Also FRIENDCHIP_PROGRESS."
        ),
    )
    p_reanalyse.add_argument(
        "--keep-going",
        "-k",
        action="store_true",
        help=("Run the remaining stages even if one fails"),
    )
    p_reanalyse.set_defaults(func=run_reanalyse_command)

    p_verify = sub.add_parser(
        "verify",
        help=(
            "Check a stage's output files again without re-running it, and "
            "update its report"
        ),
    )
    p_verify.add_argument("stage", **_STAGE_CHOICE, help="Stage to verify")
    _add_config_arg(p_verify)
    p_verify.add_argument(
        "--test",
        action="store_true",
        help="Check what a --test run of the stage writes.",
    )
    p_verify.set_defaults(func=run_verify_command)

    # Movies is a side tool (rendered from the config's movies settings), not a pipeline stage.
    # It is not in STAGES and does not participate in validate/plan.
    p_movies = sub.add_parser(
        "movies", help="Render timelapse movies from the config's movies settings"
    )
    _add_config_arg(p_movies)
    p_movies.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="The experiment directory, in place of --config.",
    )
    p_movies.add_argument(
        "--test",
        action="store_true",
        help=(
            "Short movie of the first position, written to "
            f"Movies/{VERIFICATIONS_DIR_NAME}/."
        ),
    )
    p_movies.set_defaults(func=run_movies_command)

    # Single-track diagnostic movie — a CLI-driven side tool, not a pipeline stage.
    p_stm = sub.add_parser(
        "single-track-movie",
        help="Render a log2(area) movie for one tracked cell (highest-growth by default)",
    )
    _add_config_arg(p_stm)
    p_stm.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="The experiment directory, in place of --config.",
    )
    p_stm.add_argument(
        "--channel",
        type=str,
        default="mCherry",
        help="Tracking channel folder (default: mCherry)",
    )
    p_stm.add_argument(
        "--pos",
        type=str,
        default=None,
        help='Restrict to one position, e.g. "Pos20" or "20"',
    )
    p_stm.add_argument(
        "--split",
        type=str,
        default=None,
        help='Restrict to one split, e.g. "starvedDrug" (default: every '
        "split is scanned; a trackID is only unique within one)",
    )
    p_stm.add_argument(
        "--track-id",
        type=int,
        default=None,
        help="Render a specific trackID (must still pass the frame thresholds)",
    )
    p_stm.add_argument(
        "--min-frames",
        type=int,
        default=None,
        help="Minimum finite-area frames in the track (default: 10; "
        "with --multi-track: --min-shared-frames)",
    )
    p_stm.add_argument(
        "--max-frames",
        type=int,
        default=None,
        help="Maximum finite-area frames in the track (default: 20; "
        "with --multi-track: no limit)",
    )
    p_stm.add_argument(
        "--min-growth-rate",
        type=float,
        default=None,
        help="Require the selected growth score to be >= this value",
    )
    p_stm.add_argument(
        "--max-growth-rate",
        type=float,
        default=None,
        help="Require the selected growth score to be <= this value",
    )
    p_stm.add_argument(
        "--time-between-images-min",
        type=float,
        default=None,
        help="Minutes between frames "
        "(default: growth_analysis.time_between_images_min)",
    )
    p_stm.add_argument(
        "--multi-track",
        action="store_true",
        help=(
            "No movie: one log2(area) figure of three tracks of one "
            "position and split (slow, middle and fast growers), plus two "
            "frame images"
        ),
    )
    p_stm.add_argument(
        "--min-shared-frames",
        type=int,
        default=20,
        help="--multi-track: frames all three tracks must share (default: 20)",
    )
    p_stm.add_argument(
        "--length-weight",
        type=float,
        default=0.3,
        help=(
            "--multi-track: weight of track length against growth contrast "
            "when choosing the three tracks, 0 to 1 (default: 0.3)"
        ),
    )
    p_stm.add_argument(
        "--test",
        action="store_true",
        help=(
            "One position only, written to "
            f"Movies/single_track/{VERIFICATIONS_DIR_NAME}/."
        ),
    )
    p_stm.set_defaults(func=run_single_track_movie_command)

    p_slurm = sub.add_parser(
        "generate-slurm",
        help="Generate SLURM array job scripts for running on a compute cluster",
    )
    _add_config_arg(p_slurm, default=Path(DEFAULT_CONFIG_FILENAME))
    p_slurm.add_argument(
        "--hpc-experiment-path",
        default=None,
        help="Path to the experiment directory on the cluster",
    )
    p_slurm.add_argument(
        "--hpc-repo-dir",
        default=None,
        help=(
            "Directory on the cluster that CONTAINS the FriendChip "
            "checkout, not the checkout itself"
        ),
    )
    p_slurm.add_argument(
        "--account",
        default=None,
        help="SLURM account (default: slurm.account; blank submits without --account)",
    )
    p_slurm.add_argument("--email", default=None, help="Email for job notifications")
    p_slurm.add_argument(
        "--array-concurrency",
        type=int,
        default=None,
        help="Max simultaneous array tasks (default: 2)",
    )
    p_slurm.add_argument(
        "--array-positions-per-task",
        type=int,
        default=None,
        help=(
            "Positions each array task processes (default: 1). Raise it "
            "when a GPU limit caps the array's width."
        ),
    )
    p_slurm.add_argument(
        "--cuda-module",
        default=None,
        help="CUDA module the GPU stages load, e.g. cuda/12.2",
    )
    p_slurm.set_defaults(func=generate_slurm_command)

    p_gsm = sub.add_parser(
        "growth-significance-multi",
        help=("Two-way ANOVA and figures across biological replicates"),
    )
    _gsm_input = p_gsm.add_mutually_exclusive_group(required=True)
    _gsm_input.add_argument(
        "--base-dir",
        type=Path,
        default=None,
        help="Study root directory containing unified_growth_data.csv",
    )
    _gsm_input.add_argument(
        "--growth-data",
        type=Path,
        default=None,
        help=(
            "unified_growth_data.csv, or one scope's growth_data.csv. A "
            "table with no scope is refused if its output would land in an "
            "experiment's analysis directory."
        ),
    )
    p_gsm.add_argument(
        "--expt-config",
        default=None,
        # A literal (the CLI does not import the runner helpers at startup), held
        # to `_helpers.scope.COLOUR_PRESETS` by `ColourPresetsAreListedOnceTests`.
        choices=["ProtAux", "AuxProt", "AuxAux", "AuxAuxSwapped"],
        help=(
            "Colour preset for a cell type whose rows carry no "
            "identity_colour (default: the aggregate's expt_config column)."
        ),
    )
    p_gsm.add_argument(
        "--metric",
        default="both",
        choices=[
            "both",
            "growth_rate",
            "growth_rate_all_windows",
            "growth_rate_cell_number_all_windows",
        ],
        help=(
            "Growth rate to analyse: 'both' (default: growth_rate and "
            "growth_rate_all_windows) or one column. "
            "growth_rate_cell_number_all_windows is tested on the whole "
            "chamber only."
        ),
    )
    p_gsm.add_argument(
        "--alpha", type=float, default=0.05, help="Significance level (default: 0.05)"
    )
    p_gsm.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help=(
            "Write under this directory instead. One named like a scope is "
            "refused, as is an analysis directory for a table with no scope or "
            "several."
        ),
    )
    p_gsm.set_defaults(func=run_growth_significance_multi_command)

    p_growth_model = sub.add_parser(
        "growth-model",
        help=(
            "Fit the Greulich dose-response model to one experiment or a "
            "study, with its figures"
        ),
    )
    _gm_input = p_growth_model.add_mutually_exclusive_group(required=True)
    _gm_input.add_argument(
        "--base-dir",
        type=Path,
        default=None,
        help="Study root directory containing unified_growth_data.csv",
    )
    _gm_input.add_argument(
        "--growth-data",
        type=Path,
        default=None,
        help=(
            "One scope's growth_data.csv, or unified_growth_data.csv. A "
            "table with no scope is refused if its output would land in an "
            "experiment's analysis directory."
        ),
    )
    p_growth_model.add_argument(
        "--cm-csv",
        type=Path,
        default=None,
        help="cm_concentrations.csv (only needed when --growth-data carries no dose "
        "column)",
    )
    p_growth_model.add_argument(
        "--expt-config",
        default=None,
        choices=["ProtAux", "AuxProt", "AuxAux", "AuxAuxSwapped"],  # = COLOUR_PRESETS
        help=(
            "Preset naming the cell type and colour of each channel, where "
            "the table does not (default: the experiment's setting or "
            "sample sheet)."
        ),
    )
    p_growth_model.add_argument(
        "--metric",
        default="both",
        choices=["both", "growth_rate", "growth_rate_all_windows"],
        help=(
            "Growth rate to fit: 'both' (default: growth_rate and "
            "growth_rate_all_windows) or one column."
        ),
    )
    p_growth_model.add_argument(
        "--mic-threshold",
        type=float,
        default=0.01,
        help=(
            "Growth left at the MIC, as a fraction of the drug-free rate "
            "(default: 0.01, 99%% inhibition)"
        ),
    )
    p_growth_model.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help=(
            "Write under this directory instead. One named like a scope is "
            "refused, as is an analysis directory for a table with no scope or "
            "several."
        ),
    )
    p_growth_model.set_defaults(func=run_growth_model_command)

    p_aggregate = sub.add_parser(
        "aggregate",
        help=(
            "Pool the growth data of a study's experiments into unified_growth_data.csv"
        ),
    )
    p_aggregate.add_argument(
        "--base-dir",
        type=Path,
        default=None,
        help=(
            "A folder of per-date experiment directories, e.g. one strain "
            "pair on one microscope"
        ),
    )
    p_aggregate.add_argument(
        "--study",
        type=Path,
        default=None,
        help=(
            "A study directory (friendchip_study.json, see `friendchip "
            "study sync`). The output lands beside it, with a "
            "_study_manifest.json."
        ),
    )
    p_aggregate.add_argument(
        "--roots",
        type=str,
        nargs="+",
        action="extend",
        default=None,
        help=("Experiment directories (globs allowed, repeatable). Needs --output."),
    )
    p_aggregate.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output CSV path (default: <base-dir>/unified_growth_data.csv, else "
        "beside the --study registry)",
    )
    p_aggregate.set_defaults(func=run_aggregate_command)

    p_growth_db = sub.add_parser(
        "growth-database",
        help=("Build a DuckDB database of many experiments"),
    )
    p_growth_db.add_argument(
        "--roots",
        type=str,
        nargs="+",
        action="extend",
        default=None,
        help=(
            "Experiment or Growth_rates_analysis directories (globs "
            "allowed, repeatable)."
        ),
    )
    p_growth_db.add_argument(
        "--registry",
        type=Path,
        default=None,
        help="A JSON array or newline-delimited file of roots (# comments allowed)",
    )
    p_growth_db.add_argument(
        "--study",
        type=Path,
        default=None,
        help=(
            "A study directory (friendchip_study.json). The database lands "
            "beside it, with a _study_manifest.json."
        ),
    )
    p_growth_db.add_argument(
        "--out",
        type=Path,
        default=None,
        help=(
            "Output .duckdb path (default: growth_database.duckdb in the "
            "directory the experiments share, or in the study directory)."
        ),
    )
    p_growth_db.set_defaults(func=run_growth_database_command)

    p_study = sub.add_parser(
        "study",
        help=("The experiments that belong together across microscopes"),
    )
    study_sub = p_study.add_subparsers(dest="study_subcommand", required=True)
    p_study_sync = study_sub.add_parser(
        "sync",
        help=(
            "Create or refresh one study per strain pair, and report what "
            "is new or gone. Writes nothing without --apply."
        ),
    )
    p_study_sync.add_argument(
        "--studies-root",
        required=True,
        type=Path,
        help="Where study directories live, e.g. <share>/Studies",
    )
    p_study_sync.add_argument(
        "--instruments",
        required=True,
        type=str,
        nargs="+",
        action="extend",
        help=(
            "Instrument roots whose children are pair folders (globs "
            "allowed, repeatable), e.g. '<share>/scope*' for "
            "<share>/<instrument>/<pair>/<date>"
        ),
    )
    p_study_sync.add_argument(
        "--apply", action="store_true", help="Write the registries."
    )
    p_study_sync.set_defaults(func=_study_sync_command)
    p_study_status = study_sub.add_parser(
        "status",
        help=(
            "A study's members, and whether its outputs are still built "
            "from what is on disk"
        ),
    )
    p_study_status.add_argument(
        "study_dir",
        type=Path,
        help="The study directory, which holds friendchip_study.json.",
    )
    p_study_status.set_defaults(func=_study_status_command)

    p_explore = sub.add_parser(
        "explore",
        help=(
            "Install the notebook that reads an experiment's results, and "
            "print how to open it"
        ),
    )
    _add_config_arg(
        p_explore,
        help=(
            "The experiment's config; the notebook goes into its "
            "source_directory. Without either flag: friendchip_config.json "
            "in the working directory."
        ),
    )
    p_explore.add_argument(
        "--source-dir",
        type=Path,
        default=None,
        help="Experiment directory to install the notebook in; wins over the "
        "config's source_directory.",
    )
    p_explore.set_defaults(func=run_explore_command)

    p_notify = sub.add_parser("notify", help=("Set up and test notifications"))
    notify_sub = p_notify.add_subparsers(dest="notify_subcommand", required=True)

    p_notify_discover = notify_sub.add_parser(
        "discover",
        help=(
            "Print Telegram chat IDs from recent messages to the bot. Needs "
            "FRIENDCHIP_TELEGRAM_TOKEN."
        ),
    )
    _add_config_arg(p_notify_discover, default=Path(DEFAULT_CONFIG_FILENAME))

    p_notify_test = notify_sub.add_parser(
        "test",
        help="Send a test notification through the configured backend.",
    )
    _add_config_arg(p_notify_test, default=Path(DEFAULT_CONFIG_FILENAME))

    p_notify_array = notify_sub.add_parser(
        "array-summary",
        help=(
            "Send one notification summarising a finished SLURM array. The "
            "generated submit script runs it; you rarely need to."
        ),
    )
    _add_config_arg(p_notify_array, default=Path(DEFAULT_CONFIG_FILENAME))
    p_notify_array.add_argument(
        "--stage", required=True, help="Stage name the array ran (e.g. segmentation)."
    )
    p_notify_array.add_argument(
        "--job-id", required=True, help="SLURM job id of the array to summarise."
    )

    p_notify.set_defaults(func=run_notify_command)

    p_self_update = sub.add_parser(
        "self-update",
        help=(
            "Move this install to its latest release, then reinstall and "
            "check its environments. Refuses changed files, unreleased "
            "commits, a live run or a SLURM job."
        ),
    )
    p_self_update.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Say which release it would move to and what it would run. "
            "Changes nothing but the fetched tags."
        ),
    )
    p_self_update.set_defaults(func=self_update_command)

    return parser


def main(argv: list[str] | None = None) -> int:
    """Run one `friendchip` command and return its exit status.

    A config that is not JSON stops any command with one line and status 1.

    Args:
        argv: The words after ``friendchip``; ``None`` reads the process's own.
    """
    setup_logging()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except UnreadableConfigError as exc:
        # The one door for every command's config read: a file that is not JSON
        # stops the command named in one line, never a traceback, and nothing is
        # written to it.
        print_error(
            unreadable_config_refusal(
                exc, outcome="Stopped", retry="run the command again"
            )
        )
        return 1
