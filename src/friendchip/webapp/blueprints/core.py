"""Core endpoints: HTML root, SSE event stream, state/schema, finish."""

from __future__ import annotations

import queue

from flask import (
    Blueprint,
    Response,
    jsonify,
    send_from_directory,
    stream_with_context,
)
from flask.typing import ResponseReturnValue

from friendchip.config.schema import schema_payload, section_statuses
from friendchip.config.store import (
    PIPELINE_SCRIPT_NAME,
    config_health,
    default_config,
    load_config,
    migrate_config,
)
from friendchip.runners._helpers import DENOISING_METHOD_ALIASES
from friendchip.stages.registry import stage_statuses
from friendchip.stages.reports import montage_review_status, read_stage_reports
from friendchip.webapp import server as srv
from friendchip.webapp.blueprints._base import current_state, json_object
from friendchip.webapp.detected import detected_settings
from friendchip.webapp.settings_patches import (
    _DENOISING_PARAM_DEFAULTS,
    _pipeline_settings_notes,
    _quoted_switches,
)

bp = Blueprint("core", __name__)


@bp.route("/")
@bp.route("/index.html")
def root() -> ResponseReturnValue:
    """The page itself."""
    return send_from_directory(srv._TEMPLATES_DIR, "index.html")


@bp.route("/api/events")
def api_events() -> ResponseReturnValue:
    """The stream of progress messages the page listens to; refused when too many pages
    are connected.
    """
    state = current_state()
    client_q = state.register_sse_client()
    if client_q is None:
        return Response("Too many SSE connections", status=503)

    def generate():
        try:
            yield ": connected\n\n"
            while True:
                try:
                    msg = client_q.get(timeout=20)
                    yield msg
                except queue.Empty:
                    yield ": keepalive\n\n"
        except GeneratorExit:
            pass
        finally:
            state.unregister_sse_client(client_q)

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@bp.route("/api/state")
def api_state() -> ResponseReturnValue:
    """Everything the page needs to draw itself: the config, the defaults, and the state
    of each section and stage.
    """
    state = current_state()
    config = state.config
    reports = read_stage_reports(config)
    return jsonify(
        {
            "config": config,
            "configPath": str(state.config_path) if state.config_path else None,
            "sourceDirectory": str(state.source_dir) if state.source_dir else None,
            "schema": schema_payload(),
            "statuses": stage_statuses(config),
            "sectionStatuses": section_statuses(config),
            "issues": srv._issues(config),
            "checkpoints": srv._checkpoint_statuses(config),
            # The sidebar's per-stage word: ok / running / partial / failed / never
            # finished / not run, classified by the same code `friendchip status`
            # uses, so the two never disagree. A LIST, in pipeline order — jsonify
            # sorts dict keys, so a dict would arrive alphabetical. `checkpoints`
            # stays for the raw record.
            "reports": reports,
            # [INV-26]: whether data_quality's montage has had its recorded look —
            # the same classifier `friendchip status` uses; null until data_quality
            # has succeeded.
            "montageReview": montage_review_status(config, reports),
            # The stepper's Run node: the pipeline runs from this script, not from
            # the webapp, so the webapp's last step is to hand over the command.
            "pipelineScript": (
                str(state.source_dir / PIPELINE_SCRIPT_NAME)
                if state.source_dir
                else None
            ),
            # Metadata-derived DISPLAY defaults, deliberately a sibling of `config`
            # and never merged into it — see webapp/detected.py.
            "detected": detected_settings(state.source_dir, config),
            # The shipped defaults, every section of config.store.default_config():
            # what the page shows for a value the config leaves unset (a null, a 0
            # global GPU ceiling), so the JS restates no number.
            # Never merged into `config`.
            "defaults": default_config(),
            # Each denoising method's parameters as the stage ships them (read from
            # it, the table the settings patch sanitises against), so the page keeps
            # no copy.
            "denoisingParamDefaults": _DENOISING_PARAM_DEFAULTS,
            # Every name a stored method may have, to the one its menu shows.
            "denoisingMethodAliases": DENOISING_METHOD_ALIASES,
            # What the stored pipeline settings will do that the user may not expect
            # (distances sharing one radius bundle): the same list a pipeline save
            # answers with, so the line under the field shows on opening.
            "pipelineNotes": _pipeline_settings_notes(config),
        }
    )


@bp.route("/api/schema")
def api_schema() -> ResponseReturnValue:
    """The config sections, and what each stage requires."""
    return jsonify(schema_payload())


@bp.route("/api/config/health")
def api_config_health() -> ResponseReturnValue:
    """What startup changed in this experiment's config, and what is still stale.

    Two different questions, because the webapp is not a passive reader:
    `start_config_server` **already** back-fills every current default into the
    config file and regenerates `run_pipeline.sh` before the first request. So
    the original framing of this endpoint — "warn that runners will silently use
    inline defaults" — was wrong: they will not, the file has been rewritten.

    What the user is not told is that their config *was* rewritten, which is why
    `startup_migration` (captured pre-rewrite, the only surviving record) is
    reported here. Live `config_health` is reported alongside it because one
    thing startup does NOT fix is a hand-edited `run_pipeline.sh`:
    `generate_pipeline_script` leaves a user-owned script alone, so a stale one
    survives startup and only the migrate action replaces it.

    Advisory throughout — missing keys are defaults, not breakage — so this never
    fails a page that is otherwise working.
    """
    state = current_state()
    if state.config_path is None:
        return jsonify({"stale": False, "reason": "no config loaded"})
    try:
        # Read the FILE, not `state.config`: `_safe_load_config` merges
        # `default_config()` underneath, so the in-memory copy always has every
        # current key regardless of how old the file is.
        on_disk = load_config(state.config_path)
        if not on_disk:
            return jsonify({"stale": False, "reason": "no config loaded"})
        health = config_health(on_disk, state.config_path)
    except Exception as exc:  # noqa: BLE001 - boundary: advisory banner, never 500
        return jsonify({"stale": False, "reason": f"health check failed: {exc}"})
    migration = getattr(state, "startup_migration", None) or {}
    health["startup_added_keys"] = migration.get("added_keys") or []
    health["startup_written_version"] = migration.get("written_version")
    # Why startup left the file as it was (its backup copy could not be written).
    health["startup_rewrite_skipped"] = migration.get("rewrite_skipped")
    # "open", or "save" when the copy startup could not keep was kept by the
    # first save instead, which is then what added the keys.
    health["startup_added_on"] = migration.get("added_on") or "open"
    health["stale"] = bool(
        health["missing_keys"]
        or health["startup_added_keys"]
        or health["startup_rewrite_skipped"]
        or health["script_missing_stages"]
        or health["script"] in ("missing", "stale")
    )
    health["script_name"] = PIPELINE_SCRIPT_NAME
    # Not "stale": the Update config button keeps a value as it is. The banner
    # names each switch until a save on its tab writes a bool.
    health["quoted_switches"] = _quoted_switches(on_disk)
    return jsonify(health)


@bp.route("/api/config/migrate", methods=["POST"])
def api_config_migrate() -> ResponseReturnValue:
    """Fill in keys added since setup + refresh the pipeline script.

    Defaults are merged UNDERNEATH the config, so a hand-picked crop/stab ROI
    always wins and cannot be overwritten; `migrate_config` also keeps a
    `.json.old` copy. The webapp confirms before calling this (see app.js).

    [INV-02]/[INV-03]: the path is not taken from the request. It is the
    server's own `state.config_path`, and it must equal the path derived from
    `source_directory` — the same test `_save_active_config` applies — so this
    endpoint cannot be used to write a config anywhere else.
    """
    state = current_state()
    with state.config_lock:
        config_path = state.config_path
        if config_path is None:
            return jsonify({"error": "No experiment config is loaded."}), 400
        source_dir = srv._source_dir_from_config(state.config)
        if source_dir is None:
            return jsonify({"error": "Config has no source_directory."}), 400
        expected = srv._experiment_config_path(source_dir.expanduser().resolve())
        if config_path.resolve() != expected:
            return jsonify(
                {
                    "error": "Refusing to migrate a config outside the experiment "
                    f"directory. Expected: {expected}",
                }
            ), 400
        try:
            added, removed, rewritten, script, prior = migrate_config(config_path)
        except (OSError, ValueError, RuntimeError) as exc:
            return jsonify({"error": f"Migration failed: {exc}"}), 400
        # Re-read what migrate actually wrote rather than patching our copy, so
        # the UI can never show keys the file does not have.
        state.config = load_config(config_path)
        # `migrate_config` kept the copy itself (it refuses without one), so a
        # copy startup could not keep is no longer owed.
        if state.backup_owed.pop(srv._owed_key(config_path), None) is not None:
            state.startup_migration.pop("rewrite_skipped", None)
    return jsonify(
        {
            "added": added,
            "removed": removed,
            "rewritten": rewritten,
            "script": str(script) if script else None,
            "prior_script": prior,
            "config": state.config,
        }
    )


@bp.route("/api/update")
def api_update() -> ResponseReturnValue:
    """Whether a newer FriendChip release exists, from the per-user cache only.

    The request to GitHub is made by the background check the server starts
    (``update_check.start_background_check``); this route never waits on the
    network. ``checking`` true means ask again shortly.
    """
    from friendchip import update_check

    return jsonify(update_check.notice_payload())


@bp.route("/api/update/dismiss", methods=["POST"])
def api_update_dismiss() -> ResponseReturnValue:
    """Hide the update notice for one release version; a later one shows again."""
    from friendchip import update_check

    body, refused = json_object()
    if refused:
        return jsonify({"error": refused}), 400
    version = body.get("version")
    if not isinstance(version, str) or not update_check.dismiss(version):
        return jsonify({"error": "not a release version, or the check is off"}), 400
    return jsonify(update_check.notice_payload())


@bp.route("/finish", methods=["POST"])
def finish() -> ResponseReturnValue:
    """Close the webapp."""
    current_state().finished.set()
    return "Done", 200
