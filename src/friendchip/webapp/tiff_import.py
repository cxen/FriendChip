"""The Bio2TIFF page's form for importing a folder of TIFFs.

The mapping, its checks and their wording are ``friendchip import-tiffs``'s own
(`cli.import_tiffs.plan_import`); this module only reads the form, and writes
through the webapp's one config door. Two steps, as on the command line: a preview
that writes nothing, then an import that writes exactly the mapping previewed.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any

from friendchip.cli.import_tiffs import (
    ImportRefused,
    PlannedImport,
    import_config_patch,
    plan_import,
    write_tiff_set,
)
from friendchip.config.adapters import source_dir_path

if TYPE_CHECKING:
    from friendchip.webapp.server import ServerState

Answer = tuple[int, dict[str, Any]]


def _number(payload: Mapping[str, Any], key: str, what: str) -> float | None:
    """A number box of the form; blank is None (the last import's, or the files')."""
    raw = payload.get(key)
    if raw is None or not str(raw).strip():
        return None
    try:
        value = float(str(raw))
    except ValueError:
        value = math.nan
    if not (math.isfinite(value) and value > 0):
        raise ImportRefused(f"The {what} must be a number above 0, not {raw}")
    return value


def _plan(config: Mapping[str, Any], payload: Mapping[str, Any]) -> PlannedImport:
    experiment = source_dir_path(config)
    if experiment is None:
        raise ImportRefused("Select an experiment source directory first.")
    folder = str(payload.get("folder") or "").strip()
    if not folder:
        raise ImportRefused("Give the folder that holds the TIFFs.")
    if not Path(folder).expanduser().is_absolute():
        raise ImportRefused(f"Give the folder's full path, from / on: {folder}")
    channels = payload.get("channels")
    names = {
        str(raw): str(name).strip()
        for raw, name in (channels.items() if isinstance(channels, Mapping) else ())
        if str(name).strip()
    }
    return plan_import(
        experiment,
        config,
        Path(folder),
        pattern=str(payload.get("pattern") or "").strip() or None,
        channels=names,
        leave_out=[str(payload.get("leaveOut") or "")],
        pixel_size_um=_number(payload, "pixelSizeUm", "pixel size"),
        interval_min=_number(payload, "intervalMin", "time between frames"),
    )


def _refusal(exc: ImportRefused) -> Answer:
    return 400, {
        "error": str(exc),
        "files": exc.files,
        "examples": exc.examples,
        "patterns": exc.patterns,
    }


def preview_tiff_import(state: ServerState, payload: Mapping[str, Any]) -> Answer:
    """The mapping the form's entries come to, and nothing written.

    Args:
        state: The webapp's server state; its config is read, never changed.
        payload: The form: ``folder``, ``pattern``, ``channels`` (as in the file
            names -> name), ``leaveOut``, ``pixelSizeUm`` and ``intervalMin``.
    """
    with state.config_lock:
        config = deepcopy(state.config)
    try:
        ready = _plan(config, payload)
    except ImportRefused as exc:
        return _refusal(exc)
    return 200, {"preview": ready.mapping}


def _write(state: ServerState, ready: PlannedImport) -> str:
    """Write the ``.tiffset`` and the config, or neither: the refusal, else ``""``."""
    from friendchip.webapp import server as srv

    # What a save would refuse is refused before the .tiffset exists.
    _path, refused = srv.save_config_patch(state)
    if refused:
        return refused
    before = ready.target.read_bytes() if ready.target.exists() else None
    done = False
    try:
        write_tiff_set(ready)
        patch = import_config_patch(ready, state.config)
        # A scan replaces the position groups; the config's own stay without one.
        base = (
            srv._clear_bio2tiff_group_state(state.config)
            if "positions" in patch
            else None
        )
        _path, refused = srv.save_config_patch(state, patch, base=base)
        done = not refused
        return refused
    except (ImportRefused, OSError) as exc:
        return str(exc)
    finally:
        if not done:
            if before is None:
                ready.target.unlink(missing_ok=True)
            else:
                ready.target.write_bytes(before)


def run_tiff_import(state: ServerState, payload: Mapping[str, Any]) -> Answer:
    """Write the mapping that was previewed, set the config up from it, and export.

    The export is the page's own Bio2TIFF run, so [INV-10] holds: while one is live
    the import is refused (409) and nothing is written.

    Args:
        state: The webapp's server state.
        payload: The form, as `preview_tiff_import` takes it, with ``previewed``, the
            mapping that preview gave. A folder that now maps otherwise is refused
            (409), nothing written.
    """
    from friendchip.webapp import server as srv

    previewed = payload.get("previewed")
    if not isinstance(previewed, Mapping):
        return 400, {"error": "Preview the mapping first. Nothing was written."}
    running = {
        "error": "A TIFF extraction is running. Nothing was written: import when it "
        "has finished."
    }

    def live() -> bool:
        with state.bio2tiff_run_lock:
            return srv._stage_is_running(state.bio2tiff_run_status)

    if live():
        return 409, running
    with state.config_lock:
        config = deepcopy(state.config)
    try:
        # Outside the lock: a folder on a share takes seconds, and every save waits for it.
        ready = _plan(config, payload)
    except ImportRefused as exc:
        return _refusal(exc)
    mapping = json.loads(json.dumps(ready.mapping))
    if mapping["problems"]:
        return 400, {"error": "Nothing was written.", "preview": mapping}
    if mapping != previewed:
        return 409, {
            "error": "The mapping is not the one you previewed: the folder or the "
            "settings changed since. Nothing was written. Check it again.",
            "preview": mapping,
        }
    # Held to the start of the export, whose own save waits for it: no other run can
    # start on a half-imported experiment.
    with state.config_lock:
        if source_dir_path(state.config) != source_dir_path(config):
            return 409, {"error": "Another experiment was opened. Nothing was written."}
        if live():
            return 409, running
        refused = _write(state, ready)
        if refused:
            return 400, {"error": f"Nothing was written. {refused}"}
        wrote = f"Wrote {ready.target.name} and set up {state.config_path}."
        status, run = srv._start_bio2tiff_run(state, test=False)
        body = {"message": wrote, "config": state.config, "run": run}
    if status != 202:
        why = "another one is running" if status == 409 else run.get("message")
        body["error"] = (
            f"{wrote} The export did not start: {why}. Use Start TIFF Extraction."
        )
    return status, body
