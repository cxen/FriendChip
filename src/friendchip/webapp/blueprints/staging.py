"""\"Work locally\" staging endpoints (rclone).

Stage an experiment onto a local disk so the pipeline's many small reads and
writes stay off the network share, then copy the results back. Rationale and the
measurements behind the defaults are in :mod:`friendchip.webapp.staging` and
:mod:`friendchip.rclone`.
"""

from __future__ import annotations

import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from flask import Blueprint, jsonify
from flask.typing import ResponseReturnValue

from friendchip.config.adapters import origin_directory, source_directory
from friendchip.webapp import server as srv
from friendchip.webapp import staging
from friendchip.webapp.blueprints._base import current_state, json_object
from friendchip.webapp.settings_patches import _NotASwitch, _payload_switch

bp = Blueprint("staging", __name__)


_push_lock = threading.Lock()
# `bytes`/`totalBytes`/`detail` describe the CURRENT tree only; `tree*` and
# `bytesDone` describe the copy-back as a whole. Both are needed — see
# `staging.TreeProgress` for why one rclone process per tree makes a lone byte
# counter read as a stall.
_push_status: dict[str, Any] = {
    "state": "idle",
    "message": "",
    "bytes": 0,
    "totalBytes": 0,
    "detail": "",
    "copied": [],
    "failures": [],
    "mode": "push",
    "tree": "",
    "treeIndex": 0,
    "treeCount": 0,
    "bytesDone": 0,
}


def _begin_push(mode: str, message: str) -> None:
    """Reset every field, so nothing survives from the previous copy-back.

    Listing them beats a `.clear()` + partial update: a key left behind here is a
    stale tree position shown against a fresh transfer, which is worse than no
    position at all.
    """
    _push_status.update(
        state="running",
        message=message,
        bytes=0,
        totalBytes=0,
        detail="",
        copied=[],
        failures=[],
        mode=mode,
        tree="",
        treeIndex=0,
        treeCount=0,
        bytesDone=0,
    )


def _on_tree(tree: staging.TreeProgress) -> None:
    """Publish the tree position and zero the per-tree counters with it.

    The zeroing is the point: rclone reports nothing for the first second of a
    tree, so without it the previous tree's finished byte count would sit under
    the new tree's name and briefly read as 100% of the wrong thing.
    """
    _push_status.update(
        tree=tree.path,
        treeIndex=tree.index,
        treeCount=tree.count,
        bytesDone=tree.bytes_done,
        bytes=0,
        totalBytes=0,
        detail="",
    )


@bp.route("/api/staging/status")
def api_staging_status() -> ResponseReturnValue:
    """Whether the open experiment is a working copy, where its original lies, and how a
    copy back is going.
    """
    config = current_state().config
    return jsonify(
        {
            "rcloneAvailable": bool(staging.rclone.available()),
            "rcloneVersion": staging.rclone.version(),
            "staged": staging.is_staged(config),
            "workingDirectory": source_directory(config),
            "originDirectory": origin_directory(config),
            # Set only on an ORIGIN config, and only while it is staged: "you are
            # looking at the shell, the work is over there". Without it the origin is
            # indistinguishable from an experiment that was never started.
            "stagedElsewhere": staging.staged_elsewhere(config),
            "pushBackOptions": staging.push_back_options(),
            "push": dict(_push_status),
        }
    )


@bp.route("/api/staging/preflight", methods=["POST"])
def api_staging_preflight() -> ResponseReturnValue:
    """Whether an experiment can be worked on in a local folder, and what stands in the
    way.
    """
    payload, refused = json_object()
    if refused:
        return jsonify({"ok": False, "problems": [refused]}), 400
    work_dir = str(payload.get("workingDirectory") or "").strip()
    if not work_dir:
        return jsonify({"ok": False, "problems": ["Choose a working directory."]}), 400
    config = current_state().config
    # The origin is wherever the experiment is pointing NOW — before staging that
    # is source_directory; re-running preflight on an already-staged experiment
    # must keep naming the true origin, not the working directory.
    origin = origin_directory(config) or source_directory(config)
    if not origin:
        return jsonify(
            {"ok": False, "problems": ["Select an experiment directory first."]}
        ), 400
    return jsonify(
        staging.preflight(Path(origin).expanduser(), Path(work_dir).expanduser())
    )


@bp.route("/api/staging/prepare", methods=["POST"])
def api_staging_prepare() -> ResponseReturnValue:
    """Make a local working copy of the experiment and open it."""
    payload, refused = json_object()
    if refused:
        return jsonify({"ok": False, "message": refused}), 400
    raw = str(payload.get("workingDirectory") or "").strip()
    if not raw:
        return jsonify({"ok": False, "message": "Choose a working directory."}), 400
    raw_dir = Path(raw).expanduser()

    state = current_state()
    origin_text = origin_directory(state.config) or source_directory(state.config)
    if not origin_text:
        return jsonify(
            {"ok": False, "message": "Select an experiment directory first."}
        ), 400
    origin = Path(origin_text).expanduser().resolve()
    # What the user types is a PARENT — the experiment gets its own directory
    # under it, named after the origin. Resolve before guarding so the refusals
    # apply to where the data will actually land.
    work_dir = staging.resolve_working_directory(raw_dir, origin).resolve()
    # One door: the same structural refusals preflight reports, so a user cannot
    # reach a bad working directory by skipping the preflight button.
    refusal = staging.reject_working_directory(work_dir, origin)
    if refusal:
        return jsonify({"ok": False, "message": refusal}), 400

    # Staging writes the origin's config (its breadcrumb). If startup left that
    # file alone for want of its `.json.old` copy, keep the copy first or refuse.
    with state.config_lock:
        owed = srv._owed_backup_refusal(
            state, srv._experiment_config_path(origin), state.config
        )
    if owed:
        return jsonify({"ok": False, "message": owed}), 400

    # A config this call seeds is the origin's copy and names no origin; left
    # behind by a refused move, the retry would refuse it as another
    # experiment's, so a refusal removes it (and a copy kept of it).
    work_config = staging.config_path_for(work_dir)
    seeded: list[Path] = []
    if not work_config.exists():
        backup = work_config.with_name(work_config.name + ".old")
        seeded = [work_config] + ([] if backup.exists() else [backup])
    # The origin's breadcrumb waits until the working config is saved below.
    prepared = staging.prepare(work_dir, origin, breadcrumb=False)
    if not prepared["ok"]:
        return jsonify(prepared), 400 if prepared.get("refused") else 500

    # Re-point the webapp through the SAME guarded door the directory picker uses, so
    # [INV-02]/[INV-03] hold: the config lands at <working dir>/friendchip_config.json
    # and state.config_path moves with it. Doing this by hand would trip the guard in
    # _save_active_config. The move and its save are one step. Either can be refused:
    # the `.json.old` copy cannot be written, or the file cannot be read. The webapp
    # then stays on the origin, so the page and the server agree on the folder
    # open.
    with state.config_lock:
        held = srv._held_open(state)
        path = None
        try:
            switched = srv._set_source_directory(state, str(work_dir))
            error = switched.get("error") or ""
            if not error:
                path, error = srv.save_config_patch(
                    state,
                    # Exactly one of the two staging keys is ever set. The working
                    # config inherits its content from the origin's, so clear the
                    # breadcrumb here rather than relying on `prepare` having
                    # written it after the copy — an invariant enforced beats an
                    # ordering remembered.
                    {
                        "paths": {
                            "origin_directory": str(origin),
                            "working_directory": "",
                        }
                    },
                )
        except BaseException:
            srv._restore_open(state, held)
            raise
        if error:
            srv._restore_open(state, held)
            for leftover in seeded:
                leftover.unlink(missing_ok=True)
            return jsonify(
                {
                    "ok": False,
                    "message": (
                        f"Still working in {origin}: the move to the working directory "
                        f"was refused; press Use working directory again once this is "
                        f"fixed. {error}"
                    ),
                }
            ), 400
        config_snapshot = deepcopy(state.config)

    # AFTER the working config names the origin, so a refused move never leaves
    # the origin naming a working directory that does not name it back.
    staging.record_working_directory(origin, work_dir)

    return jsonify(
        {
            "ok": True,
            "message": prepared["message"],
            "workingDirectory": str(work_dir),
            "originDirectory": str(origin),
            "configPath": str(path),
            "config": config_snapshot,
        }
    )


def _payload_selection(payload: dict[str, Any]) -> list[str]:
    """The copy-back request's ``selected`` trees, a list of names.

    An absent or null field is no selection. Anything but a list of strings (a
    bare string, an object, a number) raises naming the value, before any copy
    starts: ``[str(s) for s in ...]`` split a bare ``"analysis"`` into its
    characters.

    Args:
        payload: The request's JSON body.

    Raises:
        ValueError: ``selected`` holds something but a list of strings.
    """
    value = payload.get("selected")
    if value is None:
        return []
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return list(value)
    raise ValueError(
        f"selected = {value!r} must be a list of names; nothing was copied."
    )


@bp.route("/api/staging/push-back", methods=["POST"])
def api_staging_push_back() -> ResponseReturnValue:
    """Start copying the chosen results back to the experiment's own folder."""
    payload, refused = json_object()
    if refused:
        return jsonify({"ok": False, "message": refused}), 400
    try:
        selected = _payload_selection(payload)
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    # bool("false") ran a quoted "false" as a dry run: the switch
    # rule of every checkbox save, refused before any copy starts.
    try:
        dry_run = _payload_switch(
            payload, "dryRun", False, "dryRun", outcome="nothing was copied"
        )
    except _NotASwitch as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400

    state = current_state()
    work = source_directory(state.config)
    origin = origin_directory(state.config)
    if not origin:
        return jsonify(
            {
                "ok": False,
                "message": "This experiment is not staged — there is nowhere to copy back to.",
            }
        ), 400

    if not _push_lock.acquire(blocking=False):
        return jsonify({"ok": False, "message": "A copy-back is already running."}), 409

    def _worker() -> None:
        try:
            _begin_push("push", "Copying results back…")

            def _progress(done: int, total: int, detail: str) -> None:
                _push_status.update(bytes=done, totalBytes=total, detail=detail)

            result = staging.push_back(
                Path(work).expanduser(),
                Path(origin).expanduser(),
                selected,
                progress_cb=_progress,
                tree_cb=_on_tree,
                dry_run=dry_run,
                config=state.config,
            )
            _push_status.update(
                state="done" if result["ok"] else "failed",
                message=result["message"],
                copied=result.get("copied", []),
                failures=result.get("failures", []),
            )
        except Exception as exc:  # noqa: BLE001 - boundary: a thread has no caller
            # A RETURNED failure was handled; a RAISED one was not, so the thread
            # exited with the status still "running" from `_begin_push`. The
            # poller in staging.js asks every second until done/failed and cannot
            # tell a dead worker from a slow transfer, which is the "silence is
            # indistinguishable from not-yet" shape this repo keeps banning.
            _push_status.update(state="failed", message=f"Copy-back failed: {exc}")
        finally:
            _push_lock.release()

    threading.Thread(target=_worker, name="staging-push-back", daemon=True).start()
    return jsonify(
        {"ok": True, "message": "Copy-back started.", "push": dict(_push_status)}
    ), 202


@bp.route("/api/staging/finish", methods=["POST"])
def api_staging_finish() -> ResponseReturnValue:
    """Copy back, return the CONFIG to the origin, and re-point the webapp there.

    Deliberately not part of plain copy-back. A user may reasonably push results
    back mid-run and keep working locally, and rewriting the config then would
    unstage them under a live pipeline. This is the explicit "I am done here"
    action, and it is the only path that brings the config home — the Bio2TIFF
    scan, the hand-picked crop/stab ROIs, channel selection and factor bindings
    all live at ``<working dir>/friendchip_config.json`` and are not regenerable.
    """
    payload, refused = json_object()
    if refused:
        return jsonify({"ok": False, "message": refused}), 400
    try:
        selected = _payload_selection(payload)
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400

    state = current_state()
    work = source_directory(state.config)
    origin = origin_directory(state.config)
    if not origin:
        return jsonify(
            {
                "ok": False,
                "message": "This experiment is not staged — there is nothing to finish.",
            }
        ), 400
    if not selected:
        return jsonify(
            {"ok": False, "message": "Select at least one thing to copy back."}
        ), 400

    if not _push_lock.acquire(blocking=False):
        return jsonify({"ok": False, "message": "A copy-back is already running."}), 409

    work_path, origin_path = Path(work).expanduser(), Path(origin).expanduser()

    def _worker() -> None:
        try:
            _begin_push("finish", "Copying results back…")

            def _progress(done: int, total: int, detail: str) -> None:
                _push_status.update(bytes=done, totalBytes=total, detail=detail)

            # clear_source: Finish is the "I am done here" action, so it MOVES —
            # rclone deletes each source file only after that file has copied and
            # been checked at the destination. Plain copy-back is mid-run and must
            # never delete; that path leaves clear_source at its False default.
            result = staging.push_back(
                work_path,
                origin_path,
                selected,
                progress_cb=_progress,
                tree_cb=_on_tree,
                clear_source=True,
                config=state.config,
            )
            if not result["ok"]:
                # Never unstage on a failed copy: the results would be stranded on
                # a scratch disk the user has just been told they can delete.
                _push_status.update(
                    state="failed",
                    message=f"{result['message']} — the experiment is still staged.",
                    copied=result.get("copied", []),
                    failures=result.get("failures", []),
                )
                return
            # The config that goes home is THIS experiment's: the live one if the
            # webapp still shows the working directory, otherwise its file on
            # disk. The user may have selected another experiment during the
            # transfer, and writing that one's settings into this origin was the
            # bug this guards against.
            # An open of the origin may have left its config alone and owe its
            # `.json.old` copy: keep it first, or stop with the reason.
            origin_config = srv._experiment_config_path(origin_path)
            with state.config_lock:
                still_here = (
                    state.source_dir is not None
                    and Path(state.source_dir).resolve() == work_path.resolve()
                )
                if still_here:
                    owed = srv._owed_backup_refusal(state, origin_config, state.config)
                    if not owed:
                        staging.return_config_to_origin(
                            state.config, origin_path, work_path
                        )
            if not still_here:
                work_config = staging._load_config_at(work_path)
                with state.config_lock:
                    owed = srv._owed_backup_refusal(state, origin_config, work_config)
                if not owed:
                    staging.return_config_to_origin(work_config, origin_path, work_path)
            if owed:
                _push_status.update(
                    state="failed",
                    message=f"{owed} The experiment is still staged.",
                    copied=result.get("copied", []),
                    failures=[],
                )
                return
            if still_here:
                # Same guarded door as the directory picker, and it re-reads the
                # config we have just written — so state.config_path, [INV-02] and
                # the generated run_pipeline.sh all move to the origin together.
                # Only when the UI is still on this experiment: a newer selection
                # is the user's, and is not taken away.
                switched = srv._set_source_directory(state, str(origin_path))
                if switched.get("error"):
                    _push_status.update(state="failed", message=switched["error"])
                    return
            tail = staging.leftover_note(work_path, result.get("remaining") or [])
            _push_status.update(
                state="done",
                message=(
                    f"Moved {result['files']} file(s) back and returned the experiment "
                    f"to {origin_path}. {tail}"
                ),
                copied=result.get("copied", []),
                failures=[],
            )
        except Exception as exc:  # noqa: BLE001 - boundary: a thread has no caller
            # The dangerous half of the pair: this worker copies back and then
            # UNSTAGES, so a raise after the copy — `return_config_to_origin`
            # hitting an unwritable origin, a full disk, an interrupted share —
            # left the status at "running" while the thread exited, and the
            # poller could not tell a dead worker from a slow transfer.
            # The experiment is still staged either way; saying so
            # is the whole point.
            _push_status.update(
                state="failed",
                message=(f"Finishing failed: {exc} — the experiment is still staged."),
            )
        finally:
            _push_lock.release()

    threading.Thread(target=_worker, name="staging-finish", daemon=True).start()
    return jsonify(
        {"ok": True, "message": "Finishing…", "push": dict(_push_status)}
    ), 202
