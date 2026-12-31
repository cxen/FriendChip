"""Pure config settings-patch builders for the FriendChip webapp.

Extracted from ``server.py`` (post-review refactor, Phase 5 increment 1). Every
function here is a pure ``payload``/``config`` -> patch transform with no Flask,
no ``ServerState``, and no module-level mutable state, so it is unit-testable in
isolation and ``server.py`` imports it one-directionally (server -> this module,
never the reverse). The webapp save routes in ``server.create_flask_app`` call
these to build the deep-merge patch handed to ``apply_config_patch``.

One qualification on "pure" since 2026-08-20: the enumerated
scalars here resolve through ``_resolve_choice``, which LOGS once per distinct
unrecognised value. The return value is still a function of the inputs alone —
what changed is that discarding a value the caller asked for is no longer silent.
The dedupe state lives in the helper, not in this module.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import Any

from friendchip.config.store import LEGACY_SCALAR_VALUES, default_config
from friendchip.io.names import parse_position_index as _parse_position_index
from friendchip.io.names import position_name
from friendchip.notify import resolve_backends
from friendchip.notify._email import TRANSPORTS as EMAIL_TRANSPORTS
from friendchip.runners._helpers import (
    CONFIG_CHOICES,
    DENOISING_METHODS,
    WAVELET_MODES,
    _resolve_choice,
    chambered_images,
    denoising_param_refusal,
    name_list,
    parse_colour,
    resolve_denoise_channels,
    resolve_denoising_method,
    shown_chamber_refusal,
    unknown_declared_positions,
    with_chambers,
)
from friendchip.runners._helpers.parallel import (
    _LEGACY_BACKENDS,
    _VALID_BACKENDS,
)


def _selected_position_names(config: Mapping[str, Any]) -> list[str]:
    # positions.selected is populated by bio2tiff after a run. Before that first run
    # the webapp still needs to display "what positions are configured", so we fall
    # back to reconstructing the list from mark_and_find_groups_selection (written
    # when the user saves Bio2TIFF settings). This is intentional pre-run state
    # handling, not a backwards-compatibility shim.
    positions_section = config.get("positions")
    selected = (
        positions_section.get("selected")
        if isinstance(positions_section, Mapping)
        else []
    )
    if isinstance(selected, list) and selected:
        return name_list(selected)

    selection = (
        positions_section.get("mark_and_find_groups_selection")
        if isinstance(positions_section, Mapping)
        else {}
    )
    detected = (
        positions_section.get("mark_and_find_groups_detected")
        if isinstance(positions_section, Mapping)
        else {}
    )
    if not isinstance(selection, Mapping):
        return []
    selected_indices: list[int] = []
    for group_id, raw_meta in selection.items():
        if not isinstance(raw_meta, Mapping):
            continue
        raw_range = raw_meta.get("position_range")
        if not isinstance(raw_range, list) or len(raw_range) != 2:
            continue
        start, end = int(raw_range[0]), int(raw_range[1])
        raw_detected = detected.get(group_id) if isinstance(detected, Mapping) else []
        if isinstance(raw_detected, list) and raw_detected:
            for position in raw_detected:
                try:
                    index = int(position)
                except (TypeError, ValueError):
                    continue
                if start <= index <= end:
                    selected_indices.append(index)
        else:
            selected_indices.extend(range(start, end + 1))
    return [position_name(position) for position in sorted(set(selected_indices))]


class _NotASwitch(ValueError):
    """A checkbox field sent something but ``true`` or ``false``: refused, the key
    named."""


def _payload_switch(
    payload: Mapping[str, Any],
    field: str,
    default: bool,
    key: str,
    *,
    outcome: str = "nothing was saved",
) -> bool:
    """The checkbox ``field`` of a save request, for the config switch ``key``.

    A JSON ``true`` or ``false`` is saved as sent; an absent or null field is
    ``default``, the builder's own fallback. Anything else (the string
    ``"false"``, a ``0``, a list) raises `_NotASwitch` naming ``key`` and the
    value: ``bool()`` saved ``"false"`` as on. The stages refuse
    such a stored value too (`config_switch`), as the denoising
    save refuses ``fast_mode``.

    Args:
        payload: The request's fields, by control id.
        field: The control's id.
        default: The value for an absent or null field.
        key: The config key the field saves, named in a refusal.
        outcome: What a refusal says became of the request; a field that saves
            nothing (a copy's dry-run flag) names what did not happen instead.

    Raises:
        _NotASwitch: The field holds something but a JSON bool.
    """
    value = payload.get(field)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise _NotASwitch(f"{key} = {value!r} must be true or false (unquoted); {outcome}.")


def _kept_menu_value(
    config: Mapping[str, Any] | None,
    key: str,
    sent: Any,
    resolved: str,
    *,
    stored: Any = None,
) -> Any:
    """What a menu's save stores: ``resolved``, or the stored value sent back.

    The page paints a stored value its menu does not offer as an option of its own
    (`setMenu`) and sends it back with every save of the section, whatever was
    edited. Resolved, it became the default and nothing on the page said so. Kept, the stage that reads it still names it.

    Args:
        config: The config the save patches, read for the stored value.
        key: The dotted config key the menu saves.
        sent: The menu's value in the request.
        resolved: What ``sent`` means, as `_resolve_choice` reads it.
        stored: The stored value, for a key named by channel; ``None`` reads
            ``key`` from ``config``.
    """
    text = "" if sent is None else str(sent).strip()
    if stored is None:
        stored = _config_value(config, key)
    if text and text.lower() != resolved.lower() and text == str(stored).strip():
        return stored
    return resolved


#: The notification switches a sender reads as ON when they hold anything but a
#: JSON true or false (`notify_switch(..., invalid=True)`: off is the unsafe
#: reading there); every other one it reads as off. A sender never refuses one
#: (`TheBannerSaysWhatTheSendersReadTests` holds this to the senders).
_SENDER_READS_ON = frozenset({"smtp_starttls"})


def _quoted_switches(config: Mapping[str, Any]) -> list[dict[str, str]]:
    """Every switch ``config`` holds as something but a JSON true or false.

    The page draws a quoted ``"true"`` ticked and its tab's next save writes a
    real true (`storedOn`), while every stage refuses the stored value
    (`config_switch`); the Config health banner names each one, key and value,
    until that save (user 2026-11-30). A switch is a key whose
    shipped default is a bool, a Movies channel's ``enabled`` / ``natural``, or a
    bool parameter of the stored denoising method: every box the page ticks with
    `storedOn`. Read the FILE, never the default-merged copy. ``value`` is the
    stored value as JSON spells it (``"true"`` with its quotes); absent or null is
    no entry (the default). A ``notifications`` switch also carries ``read_as``,
    ``"off"`` or ``"on"``: no stage reads it, and a sender warns and reads it as
    that, never refusing it (`notify_switch`).
    """
    found: list[dict[str, str]] = []

    def _check(key: str, value: Any) -> None:
        if value is not None and not isinstance(value, bool):
            entry = {"key": key, "value": json.dumps(value)}
            section, _, name = key.partition(".")
            if section == "notifications":
                entry["read_as"] = "on" if name in _SENDER_READS_ON else "off"
            found.append(entry)

    def _walk(shipped: Mapping[str, Any], stored: Any, prefix: str) -> None:
        if not isinstance(stored, Mapping):
            return
        for name, default in shipped.items():
            key = f"{prefix}{name}"
            if isinstance(default, Mapping):
                _walk(default, stored.get(name), f"{key}.")
            elif isinstance(default, bool):
                _check(key, stored.get(name))

    _walk(default_config(), config, "")
    movies = config.get("movies")
    channels = movies.get("channels") if isinstance(movies, Mapping) else None
    if isinstance(channels, Mapping):
        for channel, entry in channels.items():
            if isinstance(entry, Mapping):
                for name in ("enabled", "natural"):
                    _check(f"movies.channels.{channel}.{name}", entry.get(name))
    denoising = config.get("denoising")
    if isinstance(denoising, Mapping) and isinstance(denoising.get("params"), Mapping):
        shipped = _DENOISING_PARAM_DEFAULTS.get(
            resolve_denoising_method(denoising.get("method")), {}
        )
        for name, default in shipped.items():
            if isinstance(default, bool):
                _check(f"denoising.params.{name}", denoising["params"].get(name))
    return found


def _optical_flow_settings_patch(
    payload: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    def _list_from(value: Any, default: list[str]) -> list[str]:
        if isinstance(value, list):
            return name_list(value)
        if isinstance(value, str) and value.strip():
            return [v.strip() for v in value.split(",") if v.strip()]
        return default

    _of_def = default_config()["optical_flow"]
    try:
        enabled = _payload_switch(
            payload, "enabled", _of_def["enabled"], "optical_flow.enabled"
        )
        save_visualizations = _payload_switch(
            payload,
            "saveVisualizations",
            _of_def["save_visualizations"],
            "optical_flow.save_visualizations",
        )
    except _NotASwitch as exc:
        return {}, str(exc)
    mask_types = _list_from(payload.get("maskTypes"), list(_of_def["mask_types"]))
    pairing_mode = _kept_menu_value(
        config,
        "optical_flow.pairing_mode",
        payload.get("pairingMode", _of_def["pairing_mode"]),
        _resolve_choice(
            payload.get("pairingMode", _of_def["pairing_mode"]),
            CONFIG_CHOICES["optical_flow.pairing_mode"],
            _of_def["pairing_mode"],
            setting="optical_flow.pairing_mode",
        ),
    )
    denoised_method = str(payload.get("denoisedMethod", "")).strip() or None

    patch: dict[str, Any] = {
        "optical_flow": {
            "enabled": enabled,
            "mask_types": mask_types,
            "pairing_mode": pairing_mode,
            "denoised_method": denoised_method,
            "save_visualizations": save_visualizations,
        }
    }
    return patch, ""


def _growth_of_settings_patch(
    payload: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    _gof_def = default_config()["growth_of"]
    try:
        enabled = _payload_switch(
            payload, "enabled", _gof_def["enabled"], "growth_of.enabled"
        )
    except _NotASwitch as exc:
        return {}, str(exc)
    analysis_type = _kept_menu_value(
        config,
        "growth_of.analysis_type",
        payload.get("analysisType", _gof_def["analysis_type"]),
        _resolve_choice(
            payload.get("analysisType", _gof_def["analysis_type"]),
            CONFIG_CHOICES["growth_of.analysis_type"],
            _gof_def["analysis_type"],
            setting="growth_of.analysis_type",
        ),
    )

    roi: list[int] | None = None
    raw_roi = payload.get("roi")
    if raw_roi is not None and str(raw_roi).strip():
        try:
            parsed = json.loads(str(raw_roi).strip())
            if not isinstance(parsed, list) or len(parsed) != 4:
                # Saved as no ROI, it analysed the whole frame with nothing said.
                raise ValueError(raw_roi)
            roi = [int(v) for v in parsed]
        except (TypeError, ValueError, OverflowError):
            return {}, (
                "ROI must be a JSON array [x, y, width, height] of four numbers, "
                f"not {str(raw_roi).strip()!r}"
            )

    try:
        h_slices = max(1, min(10, int(payload.get("hSlices", _gof_def["h_slices"]))))
    except (TypeError, ValueError):
        h_slices = _gof_def["h_slices"]
    try:
        v_slices = max(1, min(10, int(payload.get("vSlices", _gof_def["v_slices"]))))
    except (TypeError, ValueError):
        v_slices = _gof_def["v_slices"]
    try:
        margin = max(0, min(200, int(payload.get("margin", _gof_def["margin"]))))
    except (TypeError, ValueError):
        margin = _gof_def["margin"]

    try:
        # 0 keeps the legacy ROI-edge form; above ~0.45 the line is deep enough that
        # it encloses only the slow deep end and reads that, not the chamber.
        flux_line = max(
            0.0,
            min(
                0.45,
                float(
                    payload.get("fluxLineDepthFrac", _gof_def["flux_line_depth_frac"])
                ),
            ),
        )
    except (TypeError, ValueError):
        flux_line = _gof_def["flux_line_depth_frac"]

    frame_interval: float | None = None
    raw_fi = payload.get("frameIntervalSeconds")
    if raw_fi is not None and str(raw_fi).strip():
        try:
            frame_interval = max(0.001, float(raw_fi))
        except (TypeError, ValueError):
            return {}, "Frame interval (seconds) must be a positive number"

    patch: dict[str, Any] = {
        "growth_of": {
            "enabled": enabled,
            "analysis_type": analysis_type,
            "roi": roi,
            "h_slices": h_slices,
            "v_slices": v_slices,
            "margin": margin,
            "flux_line_depth_frac": flux_line,
            "frame_interval_seconds": frame_interval,
        }
    }
    return patch, ""


def _notifications_settings_patch(
    payload: Mapping[str, Any],
    config: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    _notif_def = default_config()["notifications"]
    # Intentional divergence from the config default (True): a save payload that omits
    # the checkbox must not silently enable notifications, so the payload-missing
    # fallback here is False (the UI always sends the actual checkbox state).
    # A switch that is not true or false is refused, the key named.
    switches = (
        ("telegramEnabled", "telegram_enabled", False),
        ("telegramTopics", "telegram_topics", _notif_def["telegram_topics"]),
        ("discordEnabled", "discord_enabled", False),
        ("discordThreads", "discord_threads", _notif_def["discord_threads"]),
        ("emailEnabled", "email_enabled", False),
        ("smtpStarttls", "smtp_starttls", _notif_def["smtp_starttls"]),
        ("emailThreads", "email_threads", _notif_def["email_threads"]),
    )
    try:
        switch = {
            key: _payload_switch(payload, field, default, f"notifications.{key}")
            for field, key, default in switches
        }
    except _NotASwitch as exc:
        return None, str(exc)
    enabled = switch["telegram_enabled"]
    raw_chat_id = payload.get("chatId")
    chat_id: int | None = None
    if raw_chat_id is not None and str(raw_chat_id).strip():
        try:
            chat_id = int(str(raw_chat_id).strip())
        except (TypeError, ValueError):
            return None, "Telegram chat ID must be a number"
    _token_env_def = _notif_def["telegram_bot_token_env"]
    _chat_id_env_def = _notif_def["telegram_chat_id_env"]
    token_env = str(payload.get("tokenEnv") or _token_env_def).strip() or _token_env_def
    chat_id_env = (
        str(payload.get("chatIdEnv") or _chat_id_env_def).strip() or _chat_id_env_def
    )

    # The backend selection — a name or a LIST of names. Validated through the
    # same door the runtime uses, so an unknown value from a stale client falls
    # back to telegram with a warning rather than quietly disabling every
    # notification. A single selection is stored as a SCALAR, so a config that
    # uses one service keeps the shape it has always had and diffs stay small.
    # No service ticked arrives as `[]` and saves as "none"; a payload without
    # the key keeps the default.
    selected = resolve_backends({"backend": payload.get("backend")})
    backend: str | list[str] = (
        selected[0] if len(selected) == 1 else (selected or "none")
    )

    _hook_env_def = _notif_def["discord_webhook_url_env"]
    hook_env = (
        str(payload.get("discordWebhookEnv") or _hook_env_def).strip() or _hook_env_def
    )
    # None, not "" — a blank field means "read the env var", and an empty string
    # would be a literal URL of zero length that _resolve_webhook_url must then
    # special-case. Keep the absent/blank distinction at the boundary.
    raw_hook = payload.get("discordWebhookUrl")
    webhook_url = (
        str(raw_hook).strip()
        if raw_hook is not None and str(raw_hook).strip()
        else None
    )

    _port_def = _notif_def["smtp_port"]
    raw_port = payload.get("smtpPort")
    smtp_port = _port_def
    if raw_port is not None and str(raw_port).strip():
        try:
            smtp_port = int(str(raw_port).strip())
        except (TypeError, ValueError):
            return None, "SMTP port must be a number"
    if not 1 <= smtp_port <= 65535:
        return None, "SMTP port must be between 1 and 65535"

    _cap_def = _notif_def["email_max_attachment_mb"]
    raw_cap = payload.get("emailMaxAttachmentMb")
    max_attachment = _cap_def
    if raw_cap is not None and str(raw_cap).strip():
        try:
            max_attachment = float(str(raw_cap).strip())
        except (TypeError, ValueError):
            return None, "Attachment budget (MiB) must be a number"
        if max_attachment < 0:
            return None, "Attachment budget (MiB) must not be negative"

    _user_env_def = _notif_def["smtp_user_env"]
    _pass_env_def = _notif_def["smtp_password_env"]
    smtp_user_env = (
        str(payload.get("smtpUserEnv") or _user_env_def).strip() or _user_env_def
    )
    smtp_pass_env = (
        str(payload.get("smtpPasswordEnv") or _pass_env_def).strip() or _pass_env_def
    )

    # None for a blank field, exactly as the Discord webhook does: "unset" and
    # "an empty string" must stay distinguishable at the boundary, or every
    # reader has to special-case a zero-length host.
    def _blank_to_none(key: str) -> str | None:
        raw = payload.get(key)
        return str(raw).strip() if raw is not None and str(raw).strip() else None

    patch: dict[str, Any] = {
        "notifications": {
            "backend": backend,
            "telegram_enabled": enabled,
            "telegram_chat_id": chat_id,
            "telegram_chat_id_env": chat_id_env,
            "telegram_bot_token_env": token_env,
            "telegram_topics": switch["telegram_topics"],
            "discord_enabled": switch["discord_enabled"],
            "discord_webhook_url": webhook_url,
            "discord_webhook_url_env": hook_env,
            "discord_threads": switch["discord_threads"],
            "email_enabled": switch["email_enabled"],
            "email_to": _blank_to_none("emailTo"),
            "email_from": _blank_to_none("emailFrom"),
            "smtp_host": _blank_to_none("smtpHost"),
            "smtp_port": smtp_port,
            "email_transport": _kept_menu_value(
                config,
                "notifications.email_transport",
                payload.get("emailTransport"),
                _resolve_choice(
                    payload.get("emailTransport"),
                    EMAIL_TRANSPORTS,
                    _notif_def["email_transport"],
                    setting="notifications.email_transport",
                ),
            ),
            "sendmail_path": (
                str(payload.get("sendmailPath") or "").strip()
                or _notif_def["sendmail_path"]
            ),
            "smtp_starttls": switch["smtp_starttls"],
            "smtp_user_env": smtp_user_env,
            "smtp_password_env": smtp_pass_env,
            "smtp_ca_bundle": _blank_to_none("smtpCaBundle"),
            "email_threads": switch["email_threads"],
            "email_max_attachment_mb": max_attachment,
        }
    }
    return patch, None


#: The open end of a movies frame range: the renderer's own unset end
#: (`runners.movies._FRAME_UNSET`), which its frame selection reads as "to the last
#: frame". Spelt here so the webapp does not import the renderer.
_OPEN_FRAME_END = 0


def _parse_frame_range_pair(
    start: Any, end: Any, *, name: str = "frame range"
) -> list[int] | None:
    """Parse a (start, end) UI pair into a ``[start, end]`` frame range.

    A blank end is an OPEN end, so the end the user did give is honoured: a
    blank start is the first frame (1) and a blank end the last
    (``_OPEN_FRAME_END``, which a typed ``0`` also is). Both blank is ``None``,
    every frame. A value that is not a whole frame number (text, a fraction,
    NaN, a bool), a start below 1 and an end below the start each raise, naming
    the range: each was saved as ``None``, every frame, with nothing said. A whole number sent as text or as a float with no
    fraction is that frame. Shared by the movies settings
    patch for both the standard-TIFF and LIF-direct frame ranges,
    and so by the live preview, which reads its settings through that patch.

    Args:
        start: The first frame field, or None / blank.
        end: The last frame field, or None / blank.
        name: The range's name in the refusal ("frame range" or "raw-file
            frame range").

    Raises:
        ValueError: A value is not a whole frame number, the start is below 1,
            or the end is below the start.
    """

    def _blank(value: Any) -> bool:
        return value is None or (isinstance(value, str) and not value.strip())

    def _whole(value: Any, which: str) -> int:
        try:
            if isinstance(value, bool):
                raise ValueError(value)
            number = float(value.strip() if isinstance(value, str) else value)
            if number != int(number):
                raise ValueError(value)
            return int(number)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(
                f'Movies {name} {which} "{value}" is not a whole frame number; '
                "give a frame number, or leave it blank."
            ) from None

    if _blank(start) and _blank(end):
        return None
    fs = 1 if _blank(start) else _whole(start, "start")
    fe = _OPEN_FRAME_END if _blank(end) else _whole(end, "end")
    shown = f"{fs}-{'' if fe == _OPEN_FRAME_END else fe}"
    if fs < 1:
        raise ValueError(
            f"Movies {name} {shown} starts below frame 1; frames are numbered from 1."
        )
    if fe != _OPEN_FRAME_END and fe < fs:
        raise ValueError(
            f"Movies {name} {shown} has its end below its start; give the first "
            "frame then the last, or leave the end blank to run to the last frame."
        )
    return [fs, fe]


def _movies_settings_patch(
    config: Mapping[str, Any],
    payload: Mapping[str, Any],
    adjusted: list[str] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """The Movies patch for ``payload``, or ``None`` and why not.

    A number outside its box's range is clamped, a fraction in a whole-number
    box is cut to a whole number, and a value that is not a number saves the
    key's default; one line per such key, naming what was typed and what was
    stored, is appended to ``adjusted``, as the Pipeline Settings save says its
    own. A blank box saves the default silently. A NaN or an
    infinity, which only a hand-built request can send, is refused, the key
    named.

    Args:
        config: The config the save patches.
        payload: The Movies tab's fields, as `getMoviesSettings()` builds them.
        adjusted: Filled with a line per value the save changed; ``None``
            keeps none (the preview reads the same door).
    """
    said: list[str] = []
    try:
        patch, error = _build_movies_settings_patch(config, payload, said)
    except _NotFinite as exc:
        return None, str(exc)
    if patch is not None and adjusted is not None:
        adjusted.extend(said)
    return patch, error


def _movies_number(
    value: Any,
    key: str,
    lo: float,
    hi: float,
    default: Any,
    said: list[str],
    *,
    whole: bool = False,
) -> Any:
    """A Movies number box's value, clamped to ``lo``..``hi`` (cut to a whole
    number when ``whole``), with a line in ``said`` for every change.

    Blank (absent, null, empty) is the default, silently; a value that is not a
    number is the default, said; a NaN or an infinity raises `_NotFinite`.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    typed: float | None = None
    if not isinstance(value, bool):
        try:
            typed = float(value)
        except (TypeError, ValueError):
            typed = None
    if typed is None:
        shown = "left unset" if default is None else f"saved {_number_text(default)}"
        said.append(f"{key}: {value!r} is not a number; {shown}")
        return default
    if not math.isfinite(typed):
        raise _NotFinite(
            f"{key} = {value!r} is not a finite number; nothing was saved."
        )
    kept = max(lo, min(hi, typed))
    why = ""
    if kept != typed:
        why = (
            f"{_number_text(typed)} is below {_number_text(lo)}"
            if hi == math.inf
            else f"{_number_text(typed)} is outside {_number_text(lo)} to "
            f"{_number_text(hi)}"
        )
    if whole:
        if not why and int(kept) != kept:
            why = f"{_number_text(typed)} is not a whole number"
        kept = int(kept)
    if why:
        said.append(f"{key}: {why}; saved {_number_text(kept)}")
    return kept


def _build_movies_settings_patch(
    config: Mapping[str, Any],
    payload: Mapping[str, Any],
    said: list[str],
) -> tuple[dict[str, Any] | None, str | None]:
    """`_movies_settings_patch` past its wrapper: ``said`` takes a line per
    value the save changed."""

    def _bound_or_none(val: Any, key: str) -> float | None:
        # A display bound: blank is "not set" (the per-frame stretch), and 0 is a
        # real bound, so the test is on absence, never on falsiness. A value that
        # is not a number is left unset and said, a NaN or an infinity refused,
        # as for every Movies number. A half-set or inverted pair is
        # kept as typed; the renderer warns and stretches (`movies._display_range`).
        return _movies_number(val, key, -math.inf, math.inf, None, said)

    _mov_def = default_config()["movies"]
    # The ranges the boxes state (`index.html` min / max); a change is said.
    fps = _movies_number(
        payload.get("fps"), "movies.fps", 1, 120, _mov_def["fps"], said, whole=True
    )
    quality = _movies_number(
        payload.get("quality"),
        "movies.quality",
        0,
        100,
        _mov_def["quality"],
        said,
        whole=True,
    )
    boost_factor = _movies_number(
        payload.get("boostFactor"),
        "movies.boost_factor",
        0.1,
        10.0,
        _mov_def["boost_factor"],
        said,
    )
    layout = _kept_menu_value(
        config,
        "movies.layout",
        payload.get("layout", _mov_def["layout"]),
        _resolve_choice(
            payload.get("layout", _mov_def["layout"]),
            CONFIG_CHOICES["movies.layout"],
            _mov_def["layout"],
            setting="movies.layout",
        ),
    )
    # A movie reads the exported Tiff/ or the raw LIF/ND2, either +/- crop/stab;
    # denoising is TIFF-only (schema v9). The retired LIF +
    # denoising mode resolves to LIF + crop/stab through the migration's table.
    tiff_source = _kept_menu_value(
        config,
        "movies.tiff_source",
        payload.get("tiffSource", _mov_def["tiff_source"]),
        _resolve_choice(
            payload.get("tiffSource", _mov_def["tiff_source"]),
            CONFIG_CHOICES["movies.tiff_source"],
            _mov_def["tiff_source"],
            setting="movies.tiff_source",
            aliases=dict(LEGACY_SCALAR_VALUES[("movies", "tiff_source")]),
        ),
    )
    # The renderer's own spellings (schema v8); the valid set is not
    # all lower-case, and `_resolve_choice` returns the canonical spelling. The old
    # Movies-tab words resolve through the migration's table, silently.
    colour_preset = _kept_menu_value(
        config,
        "movies.colour_preset",
        payload.get("colourPreset", _mov_def["colour_preset"]),
        _resolve_choice(
            payload.get("colourPreset", _mov_def["colour_preset"]),
            CONFIG_CHOICES["movies.colour_preset"],
            _mov_def["colour_preset"],
            setting="movies.colour_preset",
            aliases={
                old: new.lower()  # the door compares folded spellings
                for old, new in LEGACY_SCALAR_VALUES[
                    ("movies", "colour_preset")
                ].items()
            },
        ),
    )
    gpu_encode = _kept_menu_value(
        config,
        "movies.gpu_encode",
        payload.get("gpuEncode", _mov_def["gpu_encode"]),
        _resolve_choice(
            payload.get("gpuEncode", _mov_def["gpu_encode"]),
            CONFIG_CHOICES["movies.gpu_encode"],
            _mov_def["gpu_encode"],
            setting="movies.gpu_encode",
        ),
    )
    try:
        use_split_ranges = _payload_switch(
            payload,
            "useSplitRanges",
            _mov_def["use_split_ranges"],
            "movies.use_split_ranges",
        )
        dark_background = _payload_switch(
            payload,
            "darkBackground",
            _mov_def["dark_background"],
            "movies.dark_background",
        )
        frame_range = _parse_frame_range_pair(
            payload.get("frameRangeStart"), payload.get("frameRangeEnd")
        )
        # LIF-specific settings
        lif_frame_range = _parse_frame_range_pair(
            payload.get("lifFrameRangeStart"),
            payload.get("lifFrameRangeEnd"),
            name="raw-file frame range",
        )
    except ValueError as exc:
        return None, str(exc)

    # The display condition timeline. "lifSplits" is the superseded spelling the
    # key had while it was LIF-only; accept it so an older browser tab still saves.
    timelapse_labels: list[dict[str, Any]] | None = None
    raw_labels = payload.get("timelapseLabels")
    if not (isinstance(raw_labels, list) and raw_labels):
        raw_labels = payload.get("lifSplits")
    if isinstance(raw_labels, list) and raw_labels:
        parsed_splits: list[dict[str, Any]] = []
        for entry in raw_labels:
            if not isinstance(entry, Mapping):
                continue
            name = str(entry.get("name", "")).strip()
            sf = entry.get("startFrame")
            if sf is not None:
                start = _whole_frame(sf)
                if start is not None and start > 0:
                    parsed_splits.append({"name": name or None, "start_frame": start})
                else:
                    # Dropped, and said; the page sends every
                    # row with a start typed, as typed.
                    said.append(
                        f"movies.timelapse_labels: dropped "
                        f"{repr(name) if name else 'an unnamed label'} (start frame "
                        f"{sf!r} is not a whole number above 0)"
                    )
        if parsed_splits:
            timelapse_labels = parsed_splits

    raw_channels = payload.get("channels")
    channels: dict[str, Any] = {}
    held_channels = _config_value(config, "movies.channels")
    stored_channels = held_channels if isinstance(held_channels, Mapping) else {}
    if isinstance(raw_channels, Mapping):
        for ch_name, ch_data in raw_channels.items():
            if not isinstance(ch_name, str) or not ch_name.strip():
                continue
            where = f"movies.channels.{ch_name.strip()}"
            held = stored_channels.get(ch_name.strip())
            stored_channel = held if isinstance(held, Mapping) else {}
            # What the range is in: counts, or percentiles of the
            # experiment's readings. Always written, for the deep-merge reason below.
            range_unit = _kept_menu_value(
                config,
                "movies.channels.*.range_unit",
                ch_data.get("range_unit") if isinstance(ch_data, Mapping) else None,
                _resolve_choice(
                    ch_data.get("range_unit") if isinstance(ch_data, Mapping) else None,
                    CONFIG_CHOICES["movies.channels.*.range_unit"],
                    CONFIG_CHOICES["movies.channels.*.range_unit"][0],
                    setting="movies.channels.*.range_unit",
                ),
                stored=stored_channel.get("range_unit"),
            )
            display_min = _bound_or_none(
                ch_data.get("display_min") if isinstance(ch_data, Mapping) else None,
                f"{where}.display_min",
            )
            display_max = _bound_or_none(
                ch_data.get("display_max") if isinstance(ch_data, Mapping) else None,
                f"{where}.display_max",
            )
            # A percentile outside 0-100 means nothing: refused, naming the channel.
            # A half-set or inverted pair is kept as typed (it is what a field holds
            # mid-typing); the renderer warns and draws no range, as for counts.
            if range_unit == "percentile":
                outside = [
                    v
                    for v in (display_min, display_max)
                    if v is not None and not 0.0 <= v <= 100.0
                ]
                if outside:
                    return None, (
                        f"Movies {ch_name.strip()} range is in percentiles, which run "
                        f"from 0 to 100; got {outside[0]:g}."
                    )
            channel_switches = ch_data if isinstance(ch_data, Mapping) else {}
            try:
                enabled = _payload_switch(
                    channel_switches, "enabled", True, f"{where}.enabled"
                )
                natural = _payload_switch(
                    channel_switches, "natural", False, f"{where}.natural"
                )
            except _NotASwitch as exc:
                return None, str(exc)
            # No colour = the channel takes its position's PRESET at render time: the
            # tab sends one only for a channel the user coloured.
            # Stored as null, not omitted — the patch deep-merges ([INV-08]), so an
            # omitted key would keep the colour an older tab saved for every channel.
            colour = ch_data.get("colour") if isinstance(ch_data, Mapping) else None
            # Validate through the SAME parser the renderer reads with. The check
            # here used to be `colour.startswith("#")`, which is a narrower
            # vocabulary than the renderer's: a typed `rgba(255,0,0,0.5)` was
            # rewritten to white on save, so the value never reached the movie and
            # the field the user had just filled in came back blank-white. The page
            # asks this parser too (`/api/movies/colours`); one that
            # reaches here anyway (sent before the answer came, or by hand) is
            # saved white, and said.
            if colour is not None and parse_colour(colour) is None:
                said.append(
                    f"{where}.colour: {colour!r} is not a colour the movies can "
                    "read; saved #ffffff"
                )
                colour = "#ffffff"
            channels[ch_name.strip()] = {
                "enabled": enabled,
                "colour": colour,
                # 0.0 is a legitimate opacity (a channel deliberately invisible), so
                # the default is applied on ABSENCE, never on falsiness.
                "opacity": float(
                    _movies_number(
                        ch_data.get("opacity")
                        if isinstance(ch_data, Mapping)
                        else None,
                        f"{where}.opacity",
                        0.0,
                        1.0,
                        1.0,
                        said,
                    )
                ),
                # No tint and no boost for this channel — its own greyscale.
                "natural": natural,
                # A fixed display range (in raw counts, or percentiles with
                # `range_unit`) and a blur in px, for a fluorescence channel
                # (phase ignores both). Stored as null when
                # blank, never omitted: the patch deep-merges ([INV-08]), so an
                # omitted key would keep a range the user had just cleared.
                "display_min": display_min,
                "display_max": display_max,
                "range_unit": range_unit,
                "smooth_px": float(
                    _movies_number(
                        ch_data.get("smooth_px")
                        if isinstance(ch_data, Mapping)
                        else None,
                        f"{where}.smooth_px",
                        0.0,
                        20.0,
                        0.0,
                        said,
                    )
                ),
                # `image` draws the frame; `cell` fills each tracked cell with its
                # reporter mean minus the `paint_background` from the lineage table
                # (expression mode; the renderer refuses it, saying why, elsewhere).
                # Always written, for the same deep-merge reason.
                "paint": _kept_menu_value(
                    config,
                    "movies.channels.*.paint",
                    ch_data.get("paint") if isinstance(ch_data, Mapping) else None,
                    _resolve_choice(
                        ch_data.get("paint") if isinstance(ch_data, Mapping) else None,
                        CONFIG_CHOICES["movies.channels.*.paint"],
                        CONFIG_CHOICES["movies.channels.*.paint"][0],
                        setting="movies.channels.*.paint",
                    ),
                    stored=stored_channel.get("paint"),
                ),
                "paint_background": _kept_menu_value(
                    config,
                    "movies.channels.*.paint_background",
                    ch_data.get("paint_background")
                    if isinstance(ch_data, Mapping)
                    else None,
                    _resolve_choice(
                        ch_data.get("paint_background")
                        if isinstance(ch_data, Mapping)
                        else None,
                        CONFIG_CHOICES["movies.channels.*.paint_background"],
                        CONFIG_CHOICES["movies.channels.*.paint_background"][0],
                        setting="movies.channels.*.paint_background",
                    ),
                    stored=stored_channel.get("paint_background"),
                ),
            }

    raw_positions = payload.get("positions")
    positions: list[str] = []
    if isinstance(raw_positions, list):
        positions = name_list(raw_positions)

    # No ceiling: the grid takes any count of rows and columns from 1.
    multipanel_rows: int | None = _movies_number(
        payload.get("multipanelRows"),
        "movies.multipanel_rows",
        1,
        math.inf,
        None,
        said,
        whole=True,
    )
    multipanel_cols: int | None = _movies_number(
        payload.get("multipanelCols"),
        "movies.multipanel_cols",
        1,
        math.inf,
        None,
        said,
        whole=True,
    )

    # A FLAT LIST OF SLOT NAMES, which is what the browser sends
    # (`collectMultipanelAssignments` maps the selects to their values, "" for an
    # empty slot) and what the renderer reads (`runners/movies.py` coerces it with
    # `[str(a) for a in …]` and uses it as the explicit slot order). This handler
    # accepted only Mapping items, so every real entry was dropped, `parsed` stayed
    # empty and the setting was saved as None — the grid silently fell back to
    # automatic ordering and the user's layout was discarded. A
    # Mapping is still understood, for an older client.
    raw_assignments = payload.get("multipanelAssignments")
    multipanel_assignments: list[str] | None = None
    if isinstance(raw_assignments, list):
        parsed = [
            str(a.get("position") or "") if isinstance(a, Mapping) else str(a or "")
            for a in raw_assignments
        ]
        # All-blank is "no explicit assignment", which is what None means — not a
        # grid with every slot pinned empty.
        if any(parsed):
            multipanel_assignments = parsed

    patch: dict[str, Any] = {
        "movies": {
            "fps": fps,
            "quality": quality,
            "boost_factor": boost_factor,
            "layout": layout,
            "tiff_source": tiff_source,
            "colour_preset": colour_preset,
            "gpu_encode": gpu_encode,
            "use_split_ranges": use_split_ranges,
            "dark_background": dark_background,
            "frame_range": frame_range,
            "channels": channels,
            "positions": positions,
            "multipanel_rows": multipanel_rows,
            "multipanel_cols": multipanel_cols,
            "multipanel_assignments": multipanel_assignments,
            "lif_frame_range": lif_frame_range,
            "timelapse_labels": timelapse_labels,
            # Cleared on save: the two spellings must not disagree on disk, and the
            # runner prefers the new one, so a stale alias would be silently ignored.
            "lif_splits": None,
        }
    }
    return patch, None


_AREA_BAND_REFUSAL = (
    "Division area band must be two numbers above 0 with a comma, the smaller first, "
    "such as 0.7, 1.3, or blank"
)


def _parse_area_band(raw: object, default: object) -> list[float] | None:
    """``trackDivisionAreaBand`` → ``[lo, hi]`` or None (off).

    Accepts a "lo, hi" string, a two-item list, or blank. A missing key saves
    ``default``, the shipped band, as a missing control does for every other
    Pipeline Settings key; an explicit blank turns the band OFF (that is the only
    way to switch it off from the UI, so blank must not fall back to the default).
    Garbage is a 400 like every other malformed control.

    Args:
        raw: The ``trackDivisionAreaBand`` field of the request, or None when the
            request leaves it out.
        default: The shipped ``tracking.division_area_band``.

    Raises:
        ValueError: The field is not "lo, hi" or blank, or not 0 < lo < hi.
    """
    if raw is None:
        return list(default) if isinstance(default, list | tuple) else None
    if isinstance(raw, str):
        raw = [t for t in raw.replace(";", ",").split(",") if t.strip()]
    if not raw:
        return None
    if not isinstance(raw, list | tuple) or len(raw) != 2:
        raise ValueError(_AREA_BAND_REFUSAL)
    try:
        lo, hi = (float(raw[0]), float(raw[1]))
    except (TypeError, ValueError) as exc:
        raise ValueError(_AREA_BAND_REFUSAL) from exc
    if not (0 < lo < hi):
        raise ValueError(_AREA_BAND_REFUSAL)
    return [round(lo, 3), round(hi, 3)]


def _parse_interface_threshold(
    raw: object, distances: list[float]
) -> float | dict[str, float] | None:
    """``growthRadiusMoviesThreshold`` → one cut, or ``{"<µm>": cut}`` per distance.

    Accepts a number (the same cut at every distance), ``"5: 0.1, 10: 0.2, 15: 0.3"``
    or a mapping. ``None`` = the browser did not send it, and the key is then POPPED
    from the patch so the stored value stands (writing the default instead would
    replace a deliberate cut on every unrelated autosave). Every configured distance
    must have a cut: a save that leaves one out is a 400, never a
    silent fallback that would select that scope's cells by another distance's rule.
    """

    def cut(value: Any) -> float:
        try:
            out = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"interface threshold {value!r} is not a number") from exc
        if not 0.0 <= out <= 1.0:
            raise ValueError(f"interface threshold {out:g} must be in [0, 1]")
        return round(out, 4)

    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        if ":" not in text:
            return cut(text)
        else:
            pairs = [t for t in text.replace(";", ",").split(",") if t.strip()]
            mapping: dict[str, float] = {}
            for pair in pairs:
                if ":" not in pair:
                    raise ValueError(
                        "interface threshold must be one number or '5: 0.1, 10: 0.2, …'"
                    )
                um, value = pair.split(":", 1)
                try:
                    key = f"{float(um.strip().removesuffix('um').removesuffix('µm')):g}"
                except ValueError as exc:
                    raise ValueError(
                        f"interface threshold distance {um!r} is not a number"
                    ) from exc
                mapping[key] = cut(value)
            raw = mapping
    if isinstance(raw, dict):
        out = {f"{float(k):g}": cut(v) for k, v in raw.items()}
        missing = [d for d in distances if f"{float(d):g}" not in out]
        if missing:
            raise ValueError(
                "interface threshold has no cut for "
                + ", ".join(f"{d:g} µm" for d in missing)
                + " — give one per interface distance"
            )
        return out
    return cut(raw)


def _parse_excluded_positions(
    raw: object,
    positions: list[str],
    *,
    what: str = "excluded position",
    config: Mapping[str, Any] | None = None,
) -> list[dict[str, str]] | None:
    """Parse ``growthExcludedPositions`` into ``[{"position": "Pos02", "reason": …}]``.

    The text holds one ``Pos02: reason`` per line; the list itself is accepted too.
    ``None`` means the browser did not send the field, and the stored list stands. A
    blank text clears every exclusion. ``reporterExcludedPositions``
    (`reporter_exclusions`) is parsed here too, and *what* names the list in
    messages.

    Raises a ``ValueError`` (a 400) for what the runners refuse (`declared_exclusions`): a missing reason, a line naming no position, a position listed twice, or
    one not in *positions*, the selection this save writes
    (`unknown_declared_positions`).

    A line naming an image that *config* cuts into chambers is kept as typed. It
    excludes every selected chamber of the image, one ticked later included
    (`_hand_images_to_chambers`; user 2026-12-07), and is refused when none
    is selected. A chamber's own line beside it is kept too, and wins over it.
    """
    if raw is None:
        return None
    if isinstance(raw, str):
        entries: list[tuple[str, str]] = []
        for line in raw.splitlines():
            if not line.strip():
                continue
            pos, sep, reason = line.partition(":")
            if not sep:
                raise ValueError(
                    f"{what} {line.strip()!r}: write 'Pos02: <reason>' — "
                    "a reason is required"
                )
            entries.append((pos.strip(), reason.strip()))
    elif isinstance(raw, list):
        entries = [
            (str(e.get("position", "")).strip(), str(e.get("reason") or "").strip())
            for e in raw
            if isinstance(e, Mapping)
        ]
    else:
        raise ValueError(f"{what}s must be one 'Pos02: <reason>' per line")
    selected = {
        n for n in (_parse_position_index(p) for p in positions) if n is not None
    }
    # An image cut into chambers stands for its chambers: it is "selected" when
    # one of them is (`with_chambers` expanded *positions* already).
    images = {
        n: {
            c
            for c in (_parse_position_index(name) for name in chambers)
            if c is not None
        }
        for image, chambers in (chambered_images(config) if config else {}).items()
        if (n := _parse_position_index(image)) is not None
    }
    out: list[dict[str, str]] = []
    seen: set[int] = set()
    for pos, reason in entries:
        if (shown := shown_chamber_refusal(pos)) is not None:
            raise ValueError(f"{what} {shown}")
        number = _parse_position_index(pos)
        if number is None:
            raise ValueError(f"{what} {pos!r} is not a position (e.g. Pos02)")
        label = position_name(number)
        if not reason:
            raise ValueError(f"{what} {label} has no reason — one is required")
        if number in seen:
            raise ValueError(f"{what} {label} is listed twice")
        covers = images.get(number, {number})
        if not covers & selected and unknown_declared_positions((number,), selected):
            raise ValueError(f"{what} {label} is not one of the selected positions")
        seen.add(number)
        out.append({"position": label, "reason": " ".join(reason.split())})
    return out


def _split_tokens(value: Any) -> list[str]:
    """Split on commas AND whitespace — the dose-splits control accepts both.

    `_comma_list` splits on commas only, so `starvedDrug starvedDrug2` typed with a space
    would arrive as one split name that matches nothing, which is indistinguishable
    from "this experiment has no dose splits".
    """
    if isinstance(value, list):
        return name_list(value)
    if isinstance(value, str):
        return [part for part in re.split(r"[,\s]+", value) if part]
    return []


def _comma_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return name_list(value)
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return []


#: The largest interface distance a save keeps (µm); 0 and below are dropped too.
_MAX_DISTANCE_UM = 100000.0


def _distances_microns(
    value: Any, default: Any, said: list[str] | None = None
) -> list[float]:
    """Parse the fixed interface distances (µm) from a list or a comma string.

    An absent field keeps the default — the control may simply not be on the page
    the request came from, and silently emptying it would delete every
    `manual_<R>um` bundle. An explicitly EMPTY value is honoured as "none wanted",
    which is the only way to turn the fixed distances off.

    A value that is not a finite number above 0 and up to `_MAX_DISTANCE_UM` is
    dropped, and a value with more than 4 decimal places rounded; a phrase for
    each kind, naming the values, goes to *said*, as a clamped number box's note
    does. A repeat is dropped and the list sorted
    without a word: nothing typed is lost.

    Args:
        value: The field as the page sent it: a comma string, a list, or ``None``.
        default: The distances an absent field keeps.
        said: Filled with what the save did to a typed value; ``None`` keeps none.
    """
    if value is None:
        return [float(v) for v in (default or [])]
    items: list[Any]
    if isinstance(value, str):
        items = [part.strip() for part in value.split(",") if part.strip()]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        return [float(v) for v in (default or [])]
    out: list[float] = []
    dropped: list[str] = []
    rounded: list[str] = []
    for item in items:
        try:
            typed = float(item)
        except (TypeError, ValueError):
            dropped.append(f"{_number_text(item)} (not a number)")
            continue
        # A string the page sent is shown as a number once it reads as one.
        shown = _number_text(item if not math.isfinite(typed) else typed)
        if not math.isfinite(typed):
            dropped.append(f"{shown} (not a finite number)")
            continue
        um = round(typed, 4)
        if typed <= 0.0:
            dropped.append(f"{shown} (not above 0)")
            continue
        if um <= 0.0:
            dropped.append(f"{shown} (rounds to 0 at 4 decimal places)")
            continue
        if um > _MAX_DISTANCE_UM:
            dropped.append(f"{shown} (above {_number_text(_MAX_DISTANCE_UM)})")
            continue
        if um != typed:
            rounded.append(shown)
        if um not in out:
            out.append(um)
    if said is not None:
        if dropped:
            said.append("dropped " + _and_list(dropped))
        if rounded:
            said.append(f"rounded {_and_list(rounded)} to 4 decimal places")
    return sorted(out)


def _and_list(parts: list[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


# The alias table, the valid set and the per-method parameter defaults all used to be
# restated here — a third copy of the aliases and a second of the other two, maintained
# by hand against `_helpers/imaging.py`. They are now READ from there,
# so the webapp cannot come to accept a different set of methods, or offer a parameter
# the runner does not use, than the stage that runs.
_DENOISING_PARAM_DEFAULTS: dict[str, dict[str, Any]] = {
    name: dict(spec.get("params", {})) for name, spec in DENOISING_METHODS.items()
}


def _sanitize_denoising_method(raw: Any) -> str:
    """Delegates to the one door; kept as a name because callers here use it."""
    return resolve_denoising_method(raw)


def _cleared_box(value: Any) -> bool:
    """A box the page sends cleared: an empty or all-space string."""
    return isinstance(value, str) and not value.strip()


def _sanitize_denoising_params(
    method: str,
    raw: Any,
    *,
    from_page: bool = True,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Read the chosen method's parameters, each as its default's type.

    A blank number from the page (a cleared box, ``""``) becomes the default. A blank in
    the stored parameters is refused. An unknown ``wavelet_mode`` warns and becomes the
    default, unless it is the stored one.

    The result must pass `denoising_param_refusal`, the stage's own rule, so that a save
    cannot spoil the next run. Three kinds of
    value are kept as given, because converting them would hide them from that rule:

    * a number that does not parse;
    * a switch that is not ``true`` or ``false``, because ``bool()`` reads the string
      ``"false"`` as true;
    * a fraction for a whole-number parameter, which ``int()`` would truncate.

    Args:
        method: A key of ``DENOISING_METHODS``, already resolved.
        raw: The ``denoisingParams`` field of the request, or the stored
            ``denoising.params`` when the request carries no method.
        from_page: Whether ``raw`` came from the request (a blank is a cleared
            box) rather than from the stored config.
        config: The config the save patches: a stored ``wavelet_mode`` outside the
            menu is kept (`_kept_menu_value`).

    Raises:
        ValueError: A parameter the denoising stage cannot use, named.
    """
    defaults = _DENOISING_PARAM_DEFAULTS.get(method, {})
    source = raw if isinstance(raw, Mapping) else {}
    result: dict[str, Any] = {}
    for key, default in defaults.items():
        val = source.get(key, default)
        if isinstance(default, bool):
            # As given, for the rule to refuse a non-boolean: `bool()` saved the
            # string "false" as true, and a default would discard it.
            result[key] = val
        elif isinstance(default, int):
            if isinstance(val, float) and math.isfinite(val) and not val.is_integer():
                # As given, for the rule to refuse: `int()` saved a fractional
                # strength such as 5.7 as 5, a different value.
                result[key] = val
                continue
            try:
                result[key] = int(val)
            except (TypeError, ValueError, OverflowError):  # int(inf) overflows
                # As given, for the rule to refuse as the stage does.
                result[key] = default if from_page and _cleared_box(val) else val
        elif isinstance(default, float):
            try:
                result[key] = float(val)
            except (TypeError, ValueError):
                result[key] = default if from_page and _cleared_box(val) else val
        elif key == "wavelet_mode":
            # The stage's valid set, read as the stage reads it.
            result[key] = _kept_menu_value(
                config,
                "denoising.params.wavelet_mode",
                val,
                _resolve_choice(
                    val,
                    WAVELET_MODES,
                    default,
                    setting="denoising.params.wavelet_mode",
                ),
            )
        else:
            result[key] = str(val) if val is not None else default
    # The stage's own rule: the save refuses what the stage would.
    refusal = denoising_param_refusal(method, result)
    if refusal is not None:
        raise ValueError(refusal)
    return result


def _denoising_channels(
    config: Mapping[str, Any], raw: Any, channels: list[str]
) -> list[str] | str:
    """``denoising.channels`` from the boxes: ``"*"`` when they cover every channel.

    ``"*"`` (every channel, the shipped default) has no box of its own, so the page
    draws it as every box ticked and sends the list back; a list that names every
    selected channel is saved as ``"*"`` again, so a save of any other control
    keeps it. An absent field keeps the stored value, read as the
    stage reads it (a bare name is a one-item list). An explicitly empty
    list still means "denoise no channel".

    Args:
        config: The current config, read for the stored value when the field is
            absent.
        raw: The ``denoisingChannels`` field of the request, or None when absent.
        channels: The channels the same save selects.
    """
    if raw is None:
        return resolve_denoise_channels(config)
    if raw == "*":
        return "*"
    named = _comma_list(raw)
    every = {c.lower() for c in channels}
    if every and every <= {c.lower() for c in named}:
        return "*"
    return named


def _omnipose_model_field(
    config: Mapping[str, Any], payload: Mapping[str, Any], field: str, key: str
) -> Any:
    """``segmentation.omnipose.<key>`` from the box ``field``, blank = the built-in.

    A request without the box keeps the stored value: a page from before the box
    existed would otherwise set a trained model back to the built-in one, and the next
    run would segment everything again. A box sent back as it was drawn keeps it too,
    as the file holds it.
    """
    stored = _stored_omnipose_model(config, key)
    value = payload.get(field)
    if value is None or str(value).strip() == str(stored).strip():
        return stored
    return value.strip() if isinstance(value, str) else value


def _stored_omnipose_model(config: Mapping[str, Any], key: str) -> Any:
    """``segmentation.omnipose.<key>`` as ``config`` holds it, ``""`` when unset."""
    segmentation = config.get("segmentation")
    block = segmentation.get("omnipose") if isinstance(segmentation, Mapping) else None
    value = block.get(key) if isinstance(block, Mapping) else None
    return "" if value is None else value


def _omnipose_save_refusal(
    config: Mapping[str, Any], segmentation: Mapping[str, Any]
) -> str | None:
    """The segmentation stage's own refusal of the Omnipose settings being saved.

    Asked of ``segmentation`` as it would be saved, with ``config``'s source
    directory, where a relative model path starts. A model the save leaves
    as it was is not asked about: a path this machine cannot read may be right where
    the stage runs, and refusing it refused every later save of the page whatever was
    edited. `_pipeline_settings_notes` names it instead.
    """
    from friendchip.runners.segmentation import (
        OMNIPOSE_MODEL_KEYS,
        omnipose_setting_refusal,
    )

    changed = dict(segmentation["omnipose"])
    for key in OMNIPOSE_MODEL_KEYS:
        if changed[key] == _stored_omnipose_model(config, key):
            changed[key] = ""
    return omnipose_setting_refusal(
        {**config, "segmentation": {**segmentation, "omnipose": changed}}
    )


def _pipeline_settings_notes(config: Mapping[str, Any]) -> list[str]:
    """What the saved pipeline settings will do that the user may not expect.

    Two things. Interface distances that round to one radius bundle name
    (15 and 15.08 µm both name ``manual_15um``), so the radius stage measures the
    first and gives the others no bundle. The save still goes
    through; the radius stage and `friendchip status` say the same. And a stored
    Omnipose model this machine cannot use, which a save of anything else keeps.

    Args:
        config: The config as saved.
    """
    from friendchip.io.scopes import (
        RADIUS_BUNDLE_COLLISION_FIX,
        radius_bundle_collision_note,
        radius_bundle_collisions,
    )
    from friendchip.runners.segmentation import omnipose_model_refusals

    section = config.get("growth_radius_analysis")
    raw = section.get("distances_microns") if isinstance(section, Mapping) else None
    note = radius_bundle_collision_note(radius_bundle_collisions(raw))
    notes = [f"{note} {RADIUS_BUNDLE_COLLISION_FIX}"] if note else []
    return notes + [
        f"{refusal} Kept as stored: segmentation refuses to run wherever that is so."
        for refusal in omnipose_model_refusals(config).values()
    ]


#: Each Pipeline Settings number box: (the config key it saves, the lowest and
#: the highest value the save takes), the range its box states as ``min`` /
#: ``max`` (`EveryNumberFieldsRangeIsThePagesTests`). A value outside is clamped
#: and the save's answer says so.
NUMBER_FIELDS: dict[str, tuple[str, float, float]] = {
    "segRatioThreshold": (
        "segmentation.gfp_derivation.calibrated_ratio_threshold",
        0.0,
        1.0,
    ),
    "segPlaneFloor": ("segmentation.gfp_derivation.plane_floor", 0.0, 1.0),
    "segMinCorroborated": (
        "segmentation.gfp_derivation.min_corroborated_cells",
        0,
        10000,
    ),
    "trackMaxDist": ("tracking.max_distance", 1, 2000),
    "trackMaxAngle": ("tracking.max_angle", 1, 180),
    "trackMomentumWeight": ("tracking.momentum_weight", 0.0, 10.0),
    "segMaxGpuJobs": ("segmentation.max_gpu_jobs", 0, 64),
    "segMaskThreshold": ("segmentation.omnipose.mask_threshold", -10.0, 5.0),
    "segPresmoothSigma": ("segmentation.omnipose.presmooth_sigma", 0.0, 3.0),
    "segMinSize": ("segmentation.omnipose.min_size", 0, 100000),
    "segFlowThreshold": ("segmentation.omnipose.flow_threshold", 0.0, 10.0),
    "trackMaxGpuJobs": ("tracking.max_gpu_jobs", 0, 64),
    "growthSmoothingWindow": ("growth_movies.movie_smoothing_window", 1, 50),
    "growthSmoothingMinObs": ("growth_movies.movie_smoothing_min_obs", 1, 50),
    "growthBrightnessLo": ("growth_movies.brightness_scale.range[0]", -10.0, 100.0),
    "growthBrightnessHi": ("growth_movies.brightness_scale.range[1]", -10.0, 100.0),
    "growthBrightnessClampLo": (
        "growth_movies.brightness_scale.clamp[0]",
        -10.0,
        100.0,
    ),
    "growthBrightnessClampHi": (
        "growth_movies.brightness_scale.clamp[1]",
        -10.0,
        100.0,
    ),
    "growthSigAlpha": ("growth_significance.alpha", 0.0, 1.0),
    "growthSigDormant": ("growth_significance.dormant_threshold", 0.0, 1.0),
    "singleCellFilamentPct": ("single_cell_analysis.filament_percentile", 0.0, 100.0),
    "singleCellLongCellUm": ("single_cell_analysis.long_cell_threshold_um", 0.1, 100.0),
    "interactionFrameStride": ("interaction_model.frame_stride", 1, 1000),
    "interactionLambdaMin": (
        "interaction_model.screening_length_min_um",
        0.001,
        1000.0,
    ),
    "interactionLambdaMax": (
        "interaction_model.screening_length_max_um",
        0.01,
        10000.0,
    ),
    "dataQualityQcPositions": ("data_quality.qc_positions", 0, 1000),
    "dataQualityQcPositionSeed": ("data_quality.qc_position_seed", 0, 1000000),
    "dataQualityParitySampleFrames": ("data_quality.parity_sample_frames", 1, 1000),
    "dataQualityParityRelTol": ("data_quality.parity_rel_tol", 0.0, 1.0),
    "dataQualityMontageNTracks": ("data_quality.montage_n_tracks", 0, 200),
    "dataQualityMinTrackFrames": ("data_quality.min_track_frames", 1, 1000),
    "dataQualityIdSwitchJumpFactor": ("data_quality.id_switch_jump_factor", 0.1, 100.0),
    "dataQualityAreaRatioMax": ("data_quality.area_ratio_max", 1.0, 1000.0),
    "lineageSelectionBins": ("lineage_selection.n_phenotype_bins", 3, 200),
    "lineageSelectionMinTracks": ("lineage_selection.min_tracks_per_group", 1, 100000),
    "lineageSelectionBoundaryMargin": (
        "lineage_selection.boundary_margin_um",
        0.0,
        10000.0,
    ),
    "growthRadiusRangeMin": ("growth_radius_analysis.radius_range_um[0]", 0.01, 1000.0),
    "growthRadiusRangeMax": ("growth_radius_analysis.radius_range_um[1]", 0.01, 1000.0),
    "growthRadiusStep": ("growth_radius_analysis.radius_step_um", 0.01, 100.0),
    "growthMaxStepRate": ("growth_analysis.max_step_growth_rate_per_hour", 0.0, 100.0),
    "growthMinImageNumber": ("growth_analysis.min_image_number", 2, 1000),
    "growthMinCellsPerFrame": ("growth_analysis.min_cells_per_frame", 0, 100000),
    "growthTimeBetweenImages": ("growth_analysis.time_between_images_min", 0.1, 600.0),
    "growthRsquaredThreshold": ("growth_analysis.rsquared_threshold", 0.0, 1.0),
    "growthTimeMinFrames": ("growth_time_analysis.min_frames", 1, 1000),
    "growthRadiusTolerance": (
        "growth_radius_analysis.density_radius_tolerance",
        0.0,
        100.0,
    ),
    "growthMinPeakCorrelation": (
        "growth_radius_analysis.min_peak_correlation",
        0.0,
        1.0,
    ),
    "growthDepthBinMicrons": ("growth_depth_analysis.depth_bin_microns", 0.1, 10000.0),
    "chamberWidthMicrons": ("chamber.chamber_width_microns", 0.1, 100000.0),
    "chamberDepthMicrons": ("chamber.chamber_depth_microns", 0.1, 100000.0),
    "computeMaxGpuJobs": ("compute.max_gpu_jobs", 1, 64),
    "computeGpuMemPerJobMb": ("compute.gpu_mem_per_job_mb", 0, 131072),
    # The runner takes 0 to under 1; 0.999 is the largest the box's three
    # places keep under 1.
    "computeGpuMemHeadroom": ("compute.gpu_mem_headroom", 0.0, 0.999),
    "computeRamHeadroomFrac": ("compute.ram_headroom_frac", 0.0, 1.0),
    "computeRamReserveGb": ("compute.ram_reserve_gb", 0.0, 4096.0),
    # No ceiling: the execution layer reads both unclamped, and the
    # boxes state none.
    "computeMaxRetries": ("compute.max_retries", 0, math.inf),
    "computeRetryBackoffS": ("compute.retry_backoff_s", 0.0, math.inf),
    "computeBio2tiffMaxPositions": ("compute.bio2tiff_max_positions", 0, 64),
    "computeBio2tiffReadBatch": ("compute.bio2tiff_read_batch", 1, 256),
    "computeMaxCpus": ("compute.max_cpus", 0, 1024),
    "computeMaxRamGb": ("compute.max_ram_gb", 0.0, 16384.0),
    "computeMaxGpus": ("compute.max_gpus", 0, 64),
}


class _NotFinite(ValueError):
    """A number box sent a NaN or an infinity: refused, the key named."""


def _config_value(patch: Mapping[str, Any] | None, key: str) -> Any:
    """The value ``patch`` holds at ``key`` (``a.b``, ``a.b[0]``), or ``None``."""
    node: Any = patch
    for part in re.findall(r"[^.\[\]]+", key):
        try:
            node = node[int(part)] if part.isdigit() else node[part]
        except (KeyError, IndexError, TypeError):
            return None
    return node


def _number_text(value: Any) -> str:
    """A number as a note shows it: ``5000``, ``0.05``, ``12345.678``, a pair
    ``[10, 50]``.

    Every digit the value holds (its shortest round-trip spelling), so a note on
    a rounding shows what was typed, never six significant digits of it; a whole float is shown with no decimal point.
    """
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_number_text(v) for v in value) + "]"
    if isinstance(value, bool) or not isinstance(value, int | float):
        return repr(value)
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e16:
        return str(int(value))
    return repr(value)


def _pipeline_settings_patch(
    config: Mapping[str, Any],
    payload: Mapping[str, Any],
    adjusted: list[str] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """The Pipeline Settings patch for ``payload``, or ``None`` and why not.

    A number outside its box's range (`NUMBER_FIELDS`) is clamped, a fraction
    in a whole-number box is cut to a whole number (a GPU job limit between 0
    and 1 is raised to 1 instead) and a value with more places
    than its key keeps is rounded, and one line per such key, naming what was
    typed and what was stored, is appended to ``adjusted``; nothing is refused
    for it, so the page's other autosaves keep working (
    user, 2026-11-29). A NaN or an infinity, which only a
    hand-built request can send, is refused, the key named, as a denoising
    parameter is. A blank box saves the default silently; a value that is not a number saves it too, and is said.

    Args:
        config: The config the save patches.
        payload: The page's fields, by control id.
        adjusted: Filled with a line per number the save changed; ``None``
            keeps none.
    """
    clamped: dict[str, str] = {}
    said: list[str] = []
    try:
        patch, error = _build_pipeline_settings_patch(config, payload, clamped, said)
    except (_NotFinite, _NotASwitch) as exc:
        return None, str(exc)
    if patch is not None and adjusted is not None:
        for key, why in clamped.items():
            stored = _number_text(_config_value(patch, key))
            adjusted.append(f"{key}: {why}; saved {stored}")
        adjusted.extend(said)
    return patch, error


def _build_pipeline_settings_patch(
    config: Mapping[str, Any],
    payload: Mapping[str, Any],
    clamped: dict[str, str],
    said: list[str] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """`_pipeline_settings_patch` past its wrapper: ``clamped`` maps each key a
    number was clamped at to what the note says of it; ``said`` takes a whole
    line for any other change the save makes (an exclusion handed to an
    image's chambers)."""
    positions = _comma_list(payload.get("positions")) or _selected_position_names(
        config
    )
    channels = _comma_list(payload.get("channels"))
    if not channels:
        channels_section = config.get("channels")
        selected = (
            channels_section.get("selected")
            if isinstance(channels_section, Mapping)
            else []
        )
        channels = _comma_list(selected)
    if not positions:
        return None, "Select positions before saving pipeline settings."
    if not channels:
        return None, "Select channels before saving pipeline settings."

    denoising_channels = _denoising_channels(
        config, payload.get("denoisingChannels"), channels
    )

    # Blank is the shipped method, silently: the one door's own rule. A request
    # that does not carry the method (absent or null) keeps the stored one, read
    # through the same door, with its stored parameters: this save deep-merges
    # ([INV-08]), and the shipped method saved over a stored one changes the pixels
    # every later stage reads.
    _stored = config.get("denoising")
    _stored_denoising = _stored if isinstance(_stored, Mapping) else {}
    raw_method = payload.get("denoisingMethod")
    raw_params = payload.get("denoisingParams")
    params_from_page = True
    if raw_method is None:
        raw_method = _stored_denoising.get("method")
        if raw_params is None:
            raw_params = _stored_denoising.get("params")
            params_from_page = False
    runs_as = _sanitize_denoising_method(raw_method)
    method = _kept_menu_value(config, "denoising.method", raw_method, runs_as)
    if method not in DENOISING_METHODS and not raw_params:
        # A stored method the page has no boxes for: its parameters stand too.
        raw_params, params_from_page = _stored_denoising.get("params"), False
    try:
        params = _sanitize_denoising_params(
            runs_as, raw_params, from_page=params_from_page, config=config
        )
    except ValueError as exc:
        return None, str(exc)

    def _pb(field: str, default: bool, key: str) -> bool:
        """The checkbox ``field`` for the switch ``key`` (`_payload_switch`)."""
        return _payload_switch(payload, field, default, key)

    def _factor(key: str) -> str | None:
        """A role binding: a factor name, or "" for explicitly unbound.

        ``None`` means the payload did not carry the key at all, which is NOT the
        same as an empty binding and must leave the stored value alone. Mapping
        absent to "" made every Pipeline Settings save clear ``analysis.factors``:
        the client did not send these ids, so a real binding was destroyed by any
        unrelated edit. Measured on the 2026-07-29 experiment, where `group_by: "Medium"` was
        wiped twice simply by opening the webapp. Same class as the repo's
        "numeric config: `is None`, not `or`" rule.
        """
        v = payload.get(key)
        return str(v).strip() if v is not None else None

    def _pn_read(field: str) -> tuple[str, float, float] | None:
        """``(key, typed, clamped)`` for the number box ``field``, or ``None``.

        ``None`` for a blank or unreadable value, whose default the caller
        saves; an unreadable one (a word, a bool, a list) is recorded
        in ``clamped`` for the answer, as Movies says its own; a
        clamp into the `NUMBER_FIELDS` range is recorded too; a NaN
        or an infinity raises `_NotFinite`.
        """
        key, lo, hi = NUMBER_FIELDS[field]
        v = payload.get(field)
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        try:
            if isinstance(v, bool):
                raise TypeError(field)
            value = float(v)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
        except (TypeError, ValueError):
            clamped[key] = f"{v!r} is not a number"
            return None
        if not math.isfinite(value):
            raise _NotFinite(
                f"{key} = {v!r} is not a finite number; nothing was saved."
            )
        kept = max(lo, min(hi, value))
        if kept != value:
            clamped[key] = (
                f"{_number_text(value)} is outside {_number_text(lo)} to "
                f"{_number_text(hi)}"
            )
        return key, value, kept

    def _pn(field: str, default: float, digits: int | None = None) -> float:
        """The number box ``field`` sent, clamped, rounded to ``digits`` places.

        A rounding that changes an in-range value is recorded beside the clamps; a clamped value's note is the clamp alone.
        """
        read = _pn_read(field)
        if read is None:
            return default if digits is None else round(default, digits)
        key, typed, kept = read
        if digits is None:
            return kept
        rounded = round(kept, digits)
        if rounded != kept and key not in clamped:
            clamped[key] = (
                f"{_number_text(typed)} has more than {digits} decimal places"
            )
        return rounded

    def _pw(field: str, default: int, *, fraction_is_one: bool = False) -> int:
        """The whole-number box ``field`` sent, clamped, cut toward zero.

        A cut that changes an in-range value is recorded beside the clamps: 2.7 saves 2, and says so. ``fraction_is_one`` saves a
        value between 0 and 1 as 1, and says so: for a per-stage GPU job limit,
        whose 0 means "use the compute limit", never "fewest".
        """
        read = _pn_read(field)
        if read is None:
            return int(default)
        key, typed, kept = read
        if fraction_is_one and 0 < kept < 1:
            clamped[key] = f"{_number_text(typed)} is less than one job"
            return 1
        if int(kept) != kept and key not in clamped:
            clamped[key] = f"{_number_text(typed)} is not a whole number"
        return int(kept)

    # Fallback values come from the canonical schema (config/store.default_config)
    # so a change to a default propagates to the webapp without a second edit (D-14).
    _d = default_config()
    seg_def = _d["segmentation"]
    seg_gfp_def = seg_def["gfp_derivation"]
    trk_def = _d["tracking"]
    lin_def = _d["lineage"]
    gm_def = _d["growth_movies"]
    gsig_def = _d["growth_significance"]
    ga_def = _d["growth_analysis"]
    gta_def = _d["growth_time_analysis"]
    gra_def = _d["growth_radius_analysis"]
    grm_def = _d["growth_radius_movies"]
    sca_def = _d["single_cell_analysis"]
    gda_def = _d["growth_depth_analysis"]
    chamber_def = _d["chamber"]
    im_def = _d["interaction_model"]
    dq_def = _d["data_quality"]
    ls_def = _d["lineage_selection"]
    compute_def = _d["compute"]

    seg_use_denoised = _pb(
        "segUseDenoised", seg_def["use_denoised"], "segmentation.use_denoised"
    )
    seg_derive_gfp = _pb(
        "segDeriveGFP",
        seg_def["derive_gfp_from_phase"],
        "segmentation.derive_gfp_from_phase",
    )
    seg_derive_mcherry = _pb(
        "segDeriveMCherry",
        seg_def["derive_mcherry_from_phase"],
        "segmentation.derive_mcherry_from_phase",
    )
    seg_identity_rule = _kept_menu_value(
        config,
        "segmentation.gfp_derivation.identity_rule",
        payload.get("segIdentityRule") or seg_gfp_def["identity_rule"],
        _resolve_choice(
            payload.get("segIdentityRule") or seg_gfp_def["identity_rule"],
            CONFIG_CHOICES["segmentation.gfp_derivation.identity_rule"],
            seg_gfp_def["identity_rule"],
            setting="segmentation.gfp_derivation.identity_rule",
        ),
    )
    seg_ratio_threshold = _pn(
        "segRatioThreshold", seg_gfp_def["calibrated_ratio_threshold"], 3
    )
    seg_plane_floor = _pn("segPlaneFloor", seg_gfp_def["plane_floor"], 3)
    seg_min_corroborated = _pw(
        "segMinCorroborated", seg_gfp_def["min_corroborated_cells"]
    )
    # Per-stage channel narrowing; empty = inherit `channels.selected` (the
    # experiment's set, which must keep Phase for the stages before these two).
    trk_channels = _comma_list(payload.get("trackChannels"))
    lin_channels = _comma_list(payload.get("lineageChannels"))
    trk_method = _kept_menu_value(
        config,
        "tracking.method",
        payload.get("trackMethod"),
        _resolve_choice(
            payload.get("trackMethod"),
            CONFIG_CHOICES["tracking.method"],
            trk_def["method"],
            setting="tracking.method",
        ),
    )
    trk_max_dist = _pw("trackMaxDist", trk_def["max_distance"])
    trk_max_angle = _pw("trackMaxAngle", trk_def["max_angle"])
    trk_use_gpu = _pb("trackUseGpu", trk_def["use_gpu"], "tracking.use_gpu")
    trk_use_momentum = _pb(
        "trackUseMomentum", trk_def["use_momentum"], "tracking.use_momentum"
    )
    # hi=10: the bias is weight / 10 of the link distance, so 10 is the largest
    # weight that keeps a distance from going negative; tracking reads
    # the value unclamped.
    trk_momentum_weight = _pn("trackMomentumWeight", trk_def["momentum_weight"], 3)
    try:
        trk_division_area_band = _parse_area_band(
            payload.get("trackDivisionAreaBand"), trk_def.get("division_area_band")
        )
    except ValueError as exc:
        return None, str(exc)
    # Per-stage GPU ceilings; 0 = inherit compute.max_gpu_jobs (the sentinel, not a
    # legitimate ceiling), so a blank control keeps today's global behaviour. A
    # value between 0 and 1 is one job, as the runner reads it.
    seg_max_gpu_jobs = _pw(
        "segMaxGpuJobs", seg_def["max_gpu_jobs"], fraction_is_one=True
    )
    seg_omni_def = seg_def["omnipose"]
    seg_mask_threshold = _pn("segMaskThreshold", seg_omni_def["mask_threshold"], 2)
    seg_tile = _pb("segTile", seg_omni_def["tile"], "segmentation.omnipose.tile")
    seg_presmooth = _pn("segPresmoothSigma", seg_omni_def["presmooth_sigma"], 2)
    seg_min_size = _pw("segMinSize", seg_omni_def["min_size"])
    seg_flow_threshold = _pn("segFlowThreshold", seg_omni_def["flow_threshold"], 3)
    seg_models = {
        key: _omnipose_model_field(config, payload, field, key)
        for field, key in (
            ("segModelPhase", "model_phase"),
            ("segModelFluorescence", "model_fluorescence"),
        )
    }
    # Blank = the default scope (Phase), never "nowhere": an unticked group must not
    # silently turn the pair off.
    seg_omni_channels = _comma_list(payload.get("segOmniChannels")) or list(
        seg_omni_def["channels"]
    )
    trk_max_gpu_jobs = _pw(
        "trackMaxGpuJobs", trk_def["max_gpu_jobs"], fraction_is_one=True
    )
    lin_skip_cell_props = _pb(
        "linSkipCellProps", lin_def["skip_cell_props"], "lineage.skip_cell_props"
    )

    raw_expt_config = (
        str(payload.get("exptType") or payload.get("growthExptConfig") or "").strip()
        or None
    )
    # Blank = derive (sheet composition / folder name); a typed name wins verbatim.
    raw_experiment_group = (
        str(payload.get("growthExperimentGroup") or "").strip() or None
    )
    growth_skip_movies = _pb(
        "growthSkipMovies", gm_def["skip_movies"], "growth_movies.skip_movies"
    )
    growth_unfiltered_movies = _pb(
        "growthUnfilteredMovies",
        gm_def["unfiltered_movies"],
        "growth_movies.unfiltered_movies",
    )
    growth_smoothing_window = max(
        1, _pw("growthSmoothingWindow", gm_def["movie_smoothing_window"])
    )
    growth_smoothing_method = _kept_menu_value(
        config,
        "growth_movies.movie_smoothing_method",
        payload.get("growthSmoothingMethod") or gm_def["movie_smoothing_method"],
        _resolve_choice(
            payload.get("growthSmoothingMethod") or gm_def["movie_smoothing_method"],
            CONFIG_CHOICES["growth_movies.movie_smoothing_method"],
            gm_def["movie_smoothing_method"],
            setting="growth_movies.movie_smoothing_method",
        ),
    )
    growth_smoothing_min_obs = max(
        1, _pw("growthSmoothingMinObs", gm_def["movie_smoothing_min_obs"])
    )
    _bs_def = gm_def["brightness_scale"]
    growth_brightness_mode = _kept_menu_value(
        config,
        "growth_movies.brightness_scale.mode",
        payload.get("growthBrightnessMode") or _bs_def["mode"],
        _resolve_choice(
            payload.get("growthBrightnessMode") or _bs_def["mode"],
            CONFIG_CHOICES["growth_movies.brightness_scale.mode"],
            _bs_def["mode"],
            setting="growth_movies.brightness_scale.mode",
        ),
    )
    growth_brightness_lo = _pn("growthBrightnessLo", _bs_def["range"][0], 4)
    growth_brightness_hi = _pn("growthBrightnessHi", _bs_def["range"][1], 4)
    growth_brightness_clamp_lo = _pn("growthBrightnessClampLo", _bs_def["clamp"][0], 4)
    growth_brightness_clamp_hi = _pn("growthBrightnessClampHi", _bs_def["clamp"][1], 4)
    raw_sig_metric = (
        str(payload.get("growthSigMetric") or gsig_def["metric"]).strip()
        or gsig_def["metric"]
    )
    # The runner takes any alpha strictly between 0 and 1 (its interval is at
    # 1 - alpha), so that is the bound, the one its box states, and
    # an alpha inside it is kept as typed: no rounding rewrites a hand-set one on
    # save. Anything else is not a significance level, so the default is saved
    # and the answer says so.
    growth_sig_alpha = _pn("growthSigAlpha", gsig_def["alpha"])
    if not 0.0 < growth_sig_alpha < 1.0:
        # The box's 0 to 1, ends excluded: an end (typed, or a clamp to it) is
        # not a level, so the default is saved, and said.
        alpha_key = NUMBER_FIELDS["growthSigAlpha"][0]
        if alpha_key not in clamped:
            clamped[alpha_key] = (
                f"{_number_text(growth_sig_alpha)} is not strictly between 0 and 1"
            )
        growth_sig_alpha = gsig_def["alpha"]
    growth_sig_dormant = _pn("growthSigDormant", gsig_def["dormant_threshold"], 4)
    single_cell_filament_pct = _pn(
        "singleCellFilamentPct", sca_def["filament_percentile"], 2
    )
    single_cell_long_cell_um = _pn(
        "singleCellLongCellUm", sca_def["long_cell_threshold_um"], 3
    )
    single_cell_intensity = _pb(
        "singleCellIntensity",
        sca_def["intensity_analysis"],
        "single_cell_analysis.intensity_analysis",
    )
    interaction_frame_stride = max(
        1, _pw("interactionFrameStride", im_def["frame_stride"])
    )
    interaction_lambda_min = _pn(
        "interactionLambdaMin", im_def["screening_length_min_um"], 3
    )
    interaction_lambda_max = _pn(
        "interactionLambdaMax", im_def["screening_length_max_um"], 3
    )
    # Data-quality ground-truth QC (data_quality)
    # 0 is a legitimate value for both (all positions / seed 0), so these clamp at
    # 0 rather than 1 (numeric config: `is None`, never `or`).
    dq_qc_positions = max(0, _pw("dataQualityQcPositions", dq_def["qc_positions"]))
    dq_qc_position_seed = max(
        0, _pw("dataQualityQcPositionSeed", dq_def["qc_position_seed"])
    )
    dq_parity_sample_frames = max(
        1, _pw("dataQualityParitySampleFrames", dq_def["parity_sample_frames"])
    )
    dq_parity_rel_tol = _pn("dataQualityParityRelTol", dq_def["parity_rel_tol"], 6)
    dq_montage_n_tracks = max(
        0, _pw("dataQualityMontageNTracks", dq_def["montage_n_tracks"])
    )
    dq_min_track_frames = max(
        1, _pw("dataQualityMinTrackFrames", dq_def["min_track_frames"])
    )
    dq_id_switch_jump_factor = _pn(
        "dataQualityIdSwitchJumpFactor", dq_def["id_switch_jump_factor"], 3
    )
    dq_area_ratio_max = _pn("dataQualityAreaRatioMax", dq_def["area_ratio_max"], 3)
    # Lineage-selection (Phase C)
    ls_n_bins = max(3, _pw("lineageSelectionBins", ls_def["n_phenotype_bins"]))
    ls_min_tracks = max(
        1, _pw("lineageSelectionMinTracks", ls_def["min_tracks_per_group"])
    )
    ls_boundary_margin = _pn(
        "lineageSelectionBoundaryMargin", ls_def["boundary_margin_um"], 3
    )
    ls_intensity_phenotype = _pb(
        "lineageSelectionIntensity",
        ls_def["intensity_phenotype"],
        "lineage_selection.intensity_phenotype",
    )
    _ls_aef_raw = payload.get("lineageSelectionEndFrame")
    ls_end_frame: int | None = None
    if _ls_aef_raw not in (None, ""):
        try:
            ls_end_frame = max(0, int(_ls_aef_raw))
        except (TypeError, ValueError):
            ls_end_frame = None
    radius_movies_skip = _pb(
        "growthRadiusMoviesSkip",
        grm_def["skip_movies"],
        "growth_radius_movies.skip_movies",
    )
    raw_radius_prefix = (
        str(payload.get("growthRadiusPrefix") or "").strip() or gra_def["output_prefix"]
    )
    # The sweep in MICRONS (schema 6): these controls were labelled
    # µm while they held px. Same ids, now the µm keys.
    growth_radius_range_min = _pn(
        "growthRadiusRangeMin", gra_def["radius_range_um"][0], 4
    )
    growth_radius_range_max = _pn(
        "growthRadiusRangeMax", gra_def["radius_range_um"][1], 4
    )
    if growth_radius_range_min > growth_radius_range_max:
        # Swapped, and said. An end's own note (a clamp or a
        # rounding) moves with its value, so each line names what that end holds.
        growth_radius_range_min, growth_radius_range_max = (
            growth_radius_range_max,
            growth_radius_range_min,
        )
        start_key = NUMBER_FIELDS["growthRadiusRangeMin"][0]
        end_key = NUMBER_FIELDS["growthRadiusRangeMax"][0]
        start_note, end_note = clamped.pop(start_key, None), clamped.pop(end_key, None)
        clamped["growth_radius_analysis.radius_range_um"] = (
            "the start is above the end, so the two were swapped"
        )
        if end_note is not None:
            clamped[start_key] = end_note
        if start_note is not None:
            clamped[end_key] = start_note
    growth_radius_step = _pn("growthRadiusStep", gra_def["radius_step_um"], 4)
    # `None` = the browser did not send a calibration, and the key is then POPPED
    # from the patch below rather than written as `{}`. That distinction matters:
    # `apply_config_patch` would merge an empty dict OVER a stored scalar and
    # destroy it, and the runner's `_resolve_pixel_size_um` supports a scalar.
    # Sending the rendered per-channel fallback on every unrelated autosave is
    # what replaced a calibrated 0.20 with 0.13.
    # ONE value (schema 12). A map from a page loaded before the
    # change is reduced to its first usable value, never stored as a map.
    _raw_pxsz = payload.get("growthPixelSizeUm")
    if isinstance(_raw_pxsz, dict):
        _raw_pxsz = next(
            (
                v
                for v in _raw_pxsz.values()
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
            ),
            None,
        )
    growth_pixel_size_um: float | None
    if (
        isinstance(_raw_pxsz, (int, float))
        and not isinstance(_raw_pxsz, bool)
        and float(_raw_pxsz) > 0
    ):
        # The box's own 0.0001 to 100 and six places; a change to what was
        # typed is said beside the number boxes'.
        typed_pxsz = float(_raw_pxsz)
        growth_pixel_size_um = round(max(0.0001, min(100.0, typed_pxsz)), 6)
        if growth_pixel_size_um != typed_pxsz:
            clamped["growth_analysis.pixel_size_um"] = (
                f"{_number_text(typed_pxsz)} is outside 0.0001 to 100"
                if not 0.0001 <= typed_pxsz <= 100.0
                else f"{_number_text(typed_pxsz)} has more than 6 decimal places"
            )
    else:
        growth_pixel_size_um = None
    growth_calculate_growth = _pb(
        "growthCalculateGrowth",
        ga_def["calculate_growth"],
        "growth_analysis.calculate_growth",
    )
    growth_truncate_at_jump = _pb(
        "growthTruncateAtJump",
        ga_def["truncate_at_jump"],
        "growth_analysis.truncate_at_jump",
    )
    # NOT rounded. This is a derived physical constant — 0.2·ln2·60/dt, the old
    # per-frame gate at dt=5 — and the default carries 16 significant digits so a
    # 5-min experiment stays bit-identical to the pre-2026-08-02 policy. `round(…, 4)`
    # here rewrote it to 1.6636 on EVERY save of this section, silently loosening the
    # gate and breaking that parity; measured on a co-culture experiment, 2026-04-23.
    growth_max_step_rate = _pn(
        "growthMaxStepRate", ga_def["max_step_growth_rate_per_hour"]
    )
    growth_min_image_number = max(
        2, _pw("growthMinImageNumber", ga_def["min_image_number"])
    )
    # 0 = gate off, so the floor is 0 and not 1 (the repo's numeric-config rule).
    growth_min_cells_per_frame = _pn(
        "growthMinCellsPerFrame", ga_def["min_cells_per_frame"], 1
    )
    # An image's chambers are what is analysed, so a declaration may
    # name one: checked against the selection as the runners expand it.
    declarable = with_chambers(config, positions)
    try:
        growth_excluded_positions = _parse_excluded_positions(
            payload.get("growthExcludedPositions"),
            declarable,
            config=config,
        )
        # acquisition.reporter_excluded_positions: edited beside the
        # growth list, so it is checked against the same positions.
        reporter_excluded_positions = _parse_excluded_positions(
            payload.get("reporterExcludedPositions"),
            declarable,
            what="reporter-excluded position",
            config=config,
        )
    except ValueError as exc:
        return None, str(exc)
    growth_time_between_images = _pn(
        "growthTimeBetweenImages", ga_def["time_between_images_min"], 2
    )
    growth_rsquared_threshold = _pn(
        "growthRsquaredThreshold", ga_def["rsquared_threshold"], 4
    )

    # Growth time-series analysis (growth_time_analysis)
    gta_min_frames = max(1, _pw("growthTimeMinFrames", gta_def["min_frames"]))
    gta_selected_splits = _comma_list(payload.get("growthTimeSelectedSplits")) or None
    # `growth_analysis.selected_splits` / `growth_radius_analysis.selected_splits`:
    # blank means every split (null), an ABSENT field leaves the stored list alone
    # ([INV-08]; the control may not be on the page the request came from).
    ga_selected_splits = _comma_list(payload.get("growthSelectedSplits")) or None
    gra_selected_splits = _comma_list(payload.get("growthRadiusSelectedSplits")) or None

    # Radius correlation analysis (growth_radius_analysis)
    growth_radius_tolerance = _pn(
        "growthRadiusTolerance", gra_def["density_radius_tolerance"], 4
    )
    gra_min_peak_corr = _pn(
        "growthMinPeakCorrelation", gra_def["min_peak_correlation"], 4
    )
    # A dropped or rounded distance is said with the clamps.
    distance_notes: list[str] = []
    gra_distances = _distances_microns(
        payload.get("growthDistancesMicrons"),
        gra_def["distances_microns"],
        distance_notes,
    )
    if distance_notes:
        clamped["growth_radius_analysis.distances_microns"] = ", and ".join(
            distance_notes
        )
    # The interface threshold (`growth_radius_analysis.interface_threshold`, moved
    # from the movies section in schema 6; one cut per distance since schema 7). The
    # control keeps its id. Parsed after the distances: each needs its own cut.
    try:
        gra_interface_threshold = _parse_interface_threshold(
            payload.get("growthRadiusMoviesThreshold"), gra_distances
        )
    except ValueError as exc:
        return None, str(exc)

    # Chamber-depth growth profile (growth_depth_analysis) + nominal geometry (chamber)
    gda_depth_bin = _pn("growthDepthBinMicrons", gda_def["depth_bin_microns"], 4)
    chamber_width = _pn("chamberWidthMicrons", chamber_def["chamber_width_microns"], 2)
    chamber_depth = _pn("chamberDepthMicrons", chamber_def["chamber_depth_microns"], 2)

    # Growth movies (growth_movies)
    growth_movies_channels = _comma_list(payload.get("growthMoviesChannels"))

    # Compute / parallel-execution layer (compute)
    # Valid set and legacy set are IMPORTED, never restated: this used to hold a
    # fifth copy of `_VALID_BACKENDS` that also had to stay in step with
    # `LEGACY_SCALAR_VALUES`, and a webapp save silently rewrote a typo'd backend
    # to the default BEFORE `_resolve_backend` could ever report it.
    compute_backend = _kept_menu_value(
        config,
        "compute.backend",
        payload.get("computeBackend") or compute_def["backend"],
        _resolve_choice(
            payload.get("computeBackend") or compute_def["backend"],
            _VALID_BACKENDS,
            compute_def["backend"],
            setting="compute.backend",
            legacy=_LEGACY_BACKENDS,
        ),
    )
    # 1 to 64, the box's range; 64 as the per-stage ceilings. Read as the runner
    # reads it: a value between 0 and 1 is one job, and 0 or below is
    # unset, so the shipped default is saved, never one job. The answer
    # says either, as alpha's ends do.
    gpu_jobs_read = _pn_read("computeMaxGpuJobs")
    if gpu_jobs_read is not None and 0 < gpu_jobs_read[1] < 1:
        compute_max_gpu_jobs = 1
        clamped[gpu_jobs_read[0]] = (
            f"{_number_text(gpu_jobs_read[1])} is less than one job"
        )
    elif gpu_jobs_read is not None and gpu_jobs_read[1] < 1:
        compute_max_gpu_jobs = compute_def["max_gpu_jobs"]
        clamped[gpu_jobs_read[0]] = (
            f"{_number_text(gpu_jobs_read[1])} is below 1, which reads as unset"
        )
    else:
        compute_max_gpu_jobs = _pw("computeMaxGpuJobs", compute_def["max_gpu_jobs"])
    compute_gpu_mem_per_job = max(
        0, _pw("computeGpuMemPerJobMb", compute_def["gpu_mem_per_job_mb"])
    )
    compute_gpu_headroom = _pn(
        "computeGpuMemHeadroom", compute_def["gpu_mem_headroom"], 3
    )
    # lo=0, not 0.05: 0 commits no share of free RAM, so a RAM-sized stage runs one
    # job at a time (`_helpers._ram_admission`); a 0.05 floor rewrote it on save.
    # hi=1: the whole of the free RAM above the reserve, which the sizer takes.
    compute_ram_headroom = _pn(
        "computeRamHeadroomFrac", compute_def["ram_headroom_frac"], 3
    )
    compute_ram_reserve_gb = _pn(
        "computeRamReserveGb", compute_def["ram_reserve_gb"], 2
    )
    # No ceiling on either: the execution layer reads both unclamped.
    compute_max_retries = max(0, _pw("computeMaxRetries", compute_def["max_retries"]))
    compute_retry_backoff = _pn(
        "computeRetryBackoffS", compute_def["retry_backoff_s"], 1
    )
    compute_bio2tiff_max_positions = max(
        0, _pw("computeBio2tiffMaxPositions", compute_def["bio2tiff_max_positions"])
    )
    compute_bio2tiff_read_batch = max(
        1, _pw("computeBio2tiffReadBatch", compute_def["bio2tiff_read_batch"])
    )
    # Allocation ceilings (SLURM/HPC); 0 = auto-detect ([INV-20]).
    compute_max_cpus = max(0, _pw("computeMaxCpus", compute_def["max_cpus"]))
    compute_max_ram_gb = _pn("computeMaxRamGb", compute_def["max_ram_gb"], 2)
    compute_max_gpus = max(0, _pw("computeMaxGpus", compute_def["max_gpus"]))

    patch: dict[str, Any] = {
        "general": {
            "experiment_type": raw_expt_config,
            "experiment_group": raw_experiment_group,
        },
        "positions": {"selected": positions},
        "channels": {"selected": channels},
        "denoising": {
            "channels": denoising_channels,
            "method": method,
            "params": params,
        },
        "segmentation": {
            "use_denoised": seg_use_denoised,
            "derive_gfp_from_phase": seg_derive_gfp,
            "derive_mcherry_from_phase": seg_derive_mcherry,
            "max_gpu_jobs": seg_max_gpu_jobs,
            "omnipose": {
                "mask_threshold": seg_mask_threshold,
                "tile": seg_tile,
                "presmooth_sigma": seg_presmooth,
                "min_size": seg_min_size,
                "flow_threshold": seg_flow_threshold,
                **seg_models,
                "channels": seg_omni_channels,
            },
            "gfp_derivation": {
                "identity_rule": seg_identity_rule,
                "calibrated_ratio_threshold": seg_ratio_threshold,
                "plane_floor": seg_plane_floor,
                "min_corroborated_cells": seg_min_corroborated,
            },
        },
        "tracking": {
            "channels": trk_channels,
            "method": trk_method,
            "max_distance": trk_max_dist,
            "max_angle": trk_max_angle,
            "use_gpu": trk_use_gpu,
            "use_momentum": trk_use_momentum,
            "momentum_weight": trk_momentum_weight,
            "division_area_band": trk_division_area_band,
            "max_gpu_jobs": trk_max_gpu_jobs,
        },
        "lineage": {
            "channels": lin_channels,
            "skip_cell_props": lin_skip_cell_props,
        },
        "growth_movies": {
            "expt_config": raw_expt_config,
            "channels": growth_movies_channels,
            "skip_movies": growth_skip_movies,
            "unfiltered_movies": growth_unfiltered_movies,
            "movie_smoothing_window": growth_smoothing_window,
            "movie_smoothing_method": growth_smoothing_method,
            "movie_smoothing_min_obs": growth_smoothing_min_obs,
            "brightness_scale": {
                "mode": growth_brightness_mode,
                "range": [growth_brightness_lo, growth_brightness_hi],
                "clamp": [growth_brightness_clamp_lo, growth_brightness_clamp_hi],
            },
        },
        "growth_significance": {
            "expt_config": raw_expt_config,
            "metric": raw_sig_metric,
            "alpha": growth_sig_alpha,
            "dormant_threshold": growth_sig_dormant,
        },
        "single_cell_analysis": {
            "expt_config": raw_expt_config,
            "filament_percentile": single_cell_filament_pct,
            "long_cell_threshold_um": single_cell_long_cell_um,
            "intensity_analysis": single_cell_intensity,
        },
        "growth_depth_analysis": {
            "expt_config": raw_expt_config,
            "depth_bin_microns": gda_depth_bin,
        },
        "chamber": {
            "chamber_width_microns": chamber_width,
            "chamber_depth_microns": chamber_depth,
        },
        "interaction_model": {
            "expt_config": raw_expt_config,
            "frame_stride": interaction_frame_stride,
            "screening_length_min_um": interaction_lambda_min,
            "screening_length_max_um": interaction_lambda_max,
        },
        "data_quality": {
            "expt_config": raw_expt_config,
            "qc_positions": dq_qc_positions,
            "qc_position_seed": dq_qc_position_seed,
            "parity_sample_frames": dq_parity_sample_frames,
            "parity_rel_tol": dq_parity_rel_tol,
            "montage_n_tracks": dq_montage_n_tracks,
            "min_track_frames": dq_min_track_frames,
            "id_switch_jump_factor": dq_id_switch_jump_factor,
            "area_ratio_max": dq_area_ratio_max,
        },
        "lineage_selection": {
            "expt_config": raw_expt_config,
            "n_phenotype_bins": ls_n_bins,
            "min_tracks_per_group": ls_min_tracks,
            "boundary_margin_um": ls_boundary_margin,
            "analysis_end_frame": ls_end_frame,
            "intensity_phenotype": ls_intensity_phenotype,
            # The one Frame interval control writes both copies, so the interval
            # this stage reads first cannot drift from growth_analysis's.
            "time_between_images_min": growth_time_between_images,
        },
        # Only roles the payload actually carried. apply_config_patch deep-merges,
        # so an omitted role keeps whatever is stored ([INV-08]) — that is what
        # makes an unsent select harmless instead of destructive.
        "analysis": {
            "factors": {
                role: value
                for role, key in (
                    ("group_by", "factorGroupBy"),
                    ("dose", "factorDose"),
                )
                if (value := _factor(key)) is not None
            }
            | (
                # Sent by the browser since the control existed and read by
                # nobody, so `analysis.factors.dose_splits` could not be set,
                # changed or cleared from the UI at all. Blank means
                # UNKNOWN — a deliberate tri-state the runners read — so it maps
                # to `[]`, while an absent key still leaves the stored list alone.
                {"dose_splits": _split_tokens(payload.get("doseSplits"))}
                if payload.get("doseSplits") is not None
                else {}
            ),
        },
        "growth_analysis": {
            "pixel_size_um": growth_pixel_size_um,
            "calculate_growth": growth_calculate_growth,
            "truncate_at_jump": growth_truncate_at_jump,
            "max_step_growth_rate_per_hour": growth_max_step_rate,
            "min_image_number": growth_min_image_number,
            "min_cells_per_frame": growth_min_cells_per_frame,
            "excluded_positions": growth_excluded_positions,
            "time_between_images_min": growth_time_between_images,
            "rsquared_threshold": growth_rsquared_threshold,
            "selected_splits": ga_selected_splits,
        },
        "growth_time_analysis": {
            "min_frames": gta_min_frames,
            "selected_splits": gta_selected_splits,
        },
        "growth_radius_analysis": {
            "output_prefix": raw_radius_prefix,
            "radius_range_um": [growth_radius_range_min, growth_radius_range_max],
            "radius_step_um": growth_radius_step,
            "interface_threshold": gra_interface_threshold,
            "density_radius_tolerance": growth_radius_tolerance,
            "distances_microns": gra_distances,
            "min_peak_correlation": gra_min_peak_corr,
            "selected_splits": gra_selected_splits,
        },
        "growth_radius_movies": {
            "expt_config": raw_expt_config,
            "skip_movies": radius_movies_skip,
            "movie_smoothing_window": growth_smoothing_window,
            "movie_smoothing_method": growth_smoothing_method,
            "movie_smoothing_min_obs": growth_smoothing_min_obs,
        },
        "compute": {
            "backend": compute_backend,
            "max_gpu_jobs": compute_max_gpu_jobs,
            "gpu_mem_per_job_mb": compute_gpu_mem_per_job,
            "gpu_mem_headroom": compute_gpu_headroom,
            "ram_headroom_frac": compute_ram_headroom,
            "ram_reserve_gb": compute_ram_reserve_gb,
            "max_retries": compute_max_retries,
            "retry_backoff_s": compute_retry_backoff,
            "bio2tiff_max_positions": compute_bio2tiff_max_positions,
            "bio2tiff_read_batch": compute_bio2tiff_read_batch,
            "max_cpus": compute_max_cpus,
            "max_ram_gb": compute_max_ram_gb,
            "max_gpus": compute_max_gpus,
        },
    }
    if growth_pixel_size_um is None:
        patch["growth_analysis"].pop("pixel_size_um", None)
    if growth_excluded_positions is None:
        patch["growth_analysis"].pop("excluded_positions", None)
    if reporter_excluded_positions is not None:
        # Absent = the stored list stands, as for the growth list.
        patch["acquisition"] = {
            "reporter_excluded_positions": reporter_excluded_positions,
        }
    if payload.get("growthSelectedSplits") is None:
        patch["growth_analysis"].pop("selected_splits", None)
    if payload.get("growthRadiusSelectedSplits") is None:
        patch["growth_radius_analysis"].pop("selected_splits", None)
    if gra_interface_threshold is None:
        patch["growth_radius_analysis"].pop("interface_threshold", None)
    refusal = _omnipose_save_refusal(config, patch["segmentation"])
    if refusal is not None:
        return None, refusal
    return patch, ""


def _overall_frame_range(config: Mapping[str, Any]) -> tuple[int, int]:
    positions_section = config.get("positions") or {}
    selection = positions_section.get("mark_and_find_groups_selection") or {}
    starts: list[int] = []
    ends: list[int] = []
    for group_data in selection.values():
        if isinstance(group_data, Mapping):
            fr = group_data.get("frame_range")
            if isinstance(fr, list) and len(fr) == 2:
                try:
                    starts.append(int(fr[0]))
                    ends.append(int(fr[1]))
                except (TypeError, ValueError):
                    pass
    if starts:
        return min(starts), max(ends)
    bio2tiff = config.get("bio2tiff") or {}
    detected_count = bio2tiff.get("detected_frame_count")
    if isinstance(detected_count, int) and detected_count > 0:
        return 1, detected_count
    return 1, 1000


def _compute_split_ranges(
    frame_range: tuple[int, int],
    splits: list[tuple[str, int, int | None]],
    notes: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Resolve the table's rows into ``splits.split_ranges`` entries, in start order.

    A blank End runs to the frame before the next split's start (the last split
    to the end of the range); a typed End is kept, pulled back inside the range.
    What that drops, pulls back or leaves overlapping is appended to `notes`,
    one sentence each, and the resolved ranges are the same with or without it.

    Args:
        frame_range: The first and last frame a split may hold.
        splits: ``(name, start frame, End or None for a blank End)`` per row.
        notes: Collects what the save did to a row; None collects nothing.
    """
    if not splits:
        return []
    said = notes if notes is not None else []
    start_f, end_f = frame_range
    valid: list[tuple[str, int, int | None]] = []
    for name, s, e in sorted(splits, key=lambda x: x[1]):
        if start_f <= s <= end_f:
            valid.append((name, s, e))
        else:
            said.append(
                f"'{name}' starts at frame {s}, outside the frames "
                f"{start_f} to {end_f}: not saved"
            )
    resolved: list[dict[str, Any]] = []
    for idx, (name, s, e) in enumerate(valid):
        if e is not None:
            # Explicit end → honour it (allows a gap between splits). Clamp to [s, end_f].
            r_end = max(s, min(int(e), end_f))
            if int(e) < s:
                said.append(
                    f"'{name}': End {int(e)} is below its start {s}, "
                    f"saved as the one frame {s}"
                )
            elif int(e) > end_f:
                said.append(
                    f"'{name}': End {int(e)} is past the last frame {end_f}, "
                    f"saved as {end_f}"
                )
        else:
            # Blank end → derive contiguously (next split's start − 1), as before.
            next_start = valid[idx + 1][1] if idx + 1 < len(valid) else end_f + 1
            r_end = max(s, min(next_start - 1, end_f))
        if s <= r_end:
            resolved.append({"name": name, "start_frame": s, "range": [s, r_end]})
    for idx, first in enumerate(resolved):
        for second in resolved[idx + 1 :]:
            lo = max(first["range"][0], second["range"][0])
            hi = min(first["range"][1], second["range"][1])
            if lo <= hi:
                shared = f"frame {lo}" if lo == hi else f"frames {lo} to {hi}"
                said.append(
                    f"'{first['name']}' ({first['range'][0]} to {first['range'][1]}) "
                    f"and '{second['name']}' ({second['range'][0]} to "
                    f"{second['range'][1]}) overlap: both hold {shared}"
                )
    return resolved


def _experiment_info_patch(payload: Mapping[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    notes = str(payload.get("notes") or "").strip()
    return {"experiment": {"name": name, "notes": notes}}


def _acquisition_patch(
    payload: Mapping[str, Any], config: Mapping[str, Any] | None = None
) -> tuple[dict[str, Any] | None, str]:
    raw_bits = payload.get("digitizerBits")
    # The depths bio2tiff exports: the page offers each of them.
    # A stored value that is none of them is kept, so the card's other boxes still
    # save; bio2tiff refuses it by name.
    stored_bits = _config_value(config, "acquisition.digitizer_bits")
    if str(raw_bits) not in ("8", "12", "16") and (
        stored_bits is None or str(raw_bits) != str(stored_bits)
    ):
        return None, "Digitizer bits must be 8, 12 or 16."
    try:
        contrast = _payload_switch(
            payload, "contrastAdjustment", False, "acquisition.contrast_adjustment"
        )
        # Absent or null = keep what is stored: a caller that does not know this
        # key must not silently turn an expression experiment back into two
        # strains.
        expression = (
            None
            if payload.get("fluorescenceIsExpression") is None
            else _payload_switch(
                payload,
                "fluorescenceIsExpression",
                False,
                "acquisition.fluorescence_is_expression",
            )
        )
        # Kept when absent, for the same reason.
        nonfluorescent = (
            None
            if payload.get("nonfluorescentStrain") is None
            else _payload_switch(
                payload,
                "nonfluorescentStrain",
                False,
                "acquisition.nonfluorescent_strain",
            )
        )
    except _NotASwitch as exc:
        return None, str(exc)
    acquisition: dict[str, Any] = {
        "digitizer_bits": str(raw_bits),
        "contrast_adjustment": contrast,
    }
    if expression is not None:
        acquisition["fluorescence_is_expression"] = expression
    if nonfluorescent is not None:
        acquisition["nonfluorescent_strain"] = nonfluorescent
    # `acquisition.channel_names` is not written here: naming a channel changes
    # what is exported, so names and selection save together
    # (`webapp/channel_table.py`).
    return {"acquisition": acquisition}, ""


def _whole_frame(value: Any) -> int | None:
    """*value* as a whole frame number, or ``None`` when it is not one.

    An int, a whole float (``40.0``) or a string of an int. A fraction was cut
    (12.5 saved as 12), ``True`` read as frame 1 and an infinite float raised
    ``OverflowError`` out of the save; each is ``None`` now, for
    the caller to name. The sign is the caller's to check.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value.is_integer() else None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _split_table_rows(
    raw_splits: list[Any], notes: list[str]
) -> list[tuple[str, int, int | None]]:
    """The table's usable rows; a half-filled row is named in `notes` and left out.

    A wholly blank row (one just added) is left out without a word.
    """
    splits: list[tuple[str, int, int | None]] = []
    for number, item in enumerate(raw_splits, start=1):
        if not isinstance(item, list) or len(item) < 2:
            notes.append(f"row {number} is not a [name, start frame] row: not saved")
            continue
        name = str(item[0] if item[0] is not None else "").strip()
        raw_end = item[2] if len(item) >= 3 else None
        blank_start = item[1] is None or str(item[1]).strip() == ""
        blank_end = raw_end is None or str(raw_end).strip() == ""
        if not name and blank_start and blank_end:
            continue
        if blank_start:
            notes.append(f"row {number} ('{name}') has no start frame: not saved")
            continue
        start_frame = _whole_frame(item[1])
        if start_frame is None:
            notes.append(
                f"row {number} ('{name}') start frame {item[1]!r} is not a whole "
                "number: not saved"
            )
            continue
        end_frame = None if blank_end else _whole_frame(raw_end)
        if not blank_end and end_frame is None:
            notes.append(
                f"row {number} ('{name}') End {raw_end!r} is not a whole number: "
                "not saved"
            )
            continue
        if not name:
            notes.append(
                f"row {number} (start frame {start_frame}) has no name: not saved"
            )
        elif start_frame < 1:
            notes.append(f"'{name}' starts at frame {start_frame}, below 1: not saved")
        else:
            splits.append((name, start_frame, end_frame))
    return splits


def _splits_patch_with_notes(
    config: Mapping[str, Any], payload: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, str, list[str]]:
    """The splits table's patch, its refusal, and what the save did to the rows.

    The notes name every row the save left out, every End it pulled back and
    every pair of splits whose ranges overlap; the save still goes through.
    ``splits.auto_ends`` records the splits whose End was left blank, so the
    table can be drawn with those Ends blank again; ``split_ranges`` keeps its
    three keys per entry, which every stage and the warehouse's digest read.

    Args:
        config: The open config; its frame ranges bound the splits.
        payload: The request body, ``{"splits": [[name, start, End], ...]}``.
    """
    raw_splits = payload.get("splits")
    if not isinstance(raw_splits, list):
        return (
            None,
            "Expected splits as a list of [name, start_frame(, end_frame)] rows.",
            [],
        )
    notes: list[str] = []
    splits = _split_table_rows(raw_splits, notes)
    from friendchip.io.splits import split_name_collisions

    problems = split_name_collisions(n for n, _s, _e in splits)
    if problems:
        return None, "; ".join(problems) + ".", []
    frame_range = _overall_frame_range(config)
    split_ranges = _compute_split_ranges(frame_range, splits, notes)
    saved = {r["name"] for r in split_ranges}
    patch: dict[str, Any] = {
        "splits": {
            "selected": [r["name"] for r in split_ranges],
            "split_ranges": split_ranges,
            "auto_ends": [
                name
                for name, _s, e in sorted(splits, key=lambda x: x[1])
                if e is None and name in saved
            ],
        }
    }
    return patch, "", notes
