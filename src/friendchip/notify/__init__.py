"""Pipeline notifications — one door, one contract, several backends.

``notify_stage_result`` is the single door every stage goes through and it
**never raises**: a notification failure must not change a stage's outcome.
``ensure_experiment_topic`` pre-creates the per-experiment thread at a calm
moment (see its docstring for why that matters).

Which backends run is ``notifications.backend``. It accepts a **single name** —
``telegram`` (the default, so every config already on disk is unchanged),
``discord``, ``email``, ``none`` — or a **list**, in which case every named
backend that is also enabled sends. Each backend still carries its own
``*_enabled`` flag, so selecting a backend and switching notifications on stay
separate decisions; the flag decides *whether*, the selection decides *which*.

Two rules the fan-out has to keep. **One backend's failure must not suppress the
others** — each send is attempted independently, so a dead relay cannot silence a
working chat. And **a selected, enabled backend that is structurally
unconfigured warns once**, rather than dropping every message at debug level:
"never raise" protects the stage's OUTCOME from a flaky network, it is not a
reason to stay quiet about a permanent local fault that will drop every message
of every stage until a human edits a file.

The layout:

* ``_common``   — HTTP primitives, the three-valued routing enum, config
                  readers, and the *structured* message every backend renders.
* ``_telegram`` — the original backend; its rendering is byte-identical to what
                  this module emitted before the seam went in.
* ``_discord``  — webhook-only, with per-experiment forum threads.
* ``_email``    — SMTP, with RFC 5322 threading. The only backend whose payload
                  never leaves the institution; that is why it exists, and it is
                  a different argument from Discord's (setup friction).

A new backend implements the same four questions — is it enabled, are its
credentials present, where does this experiment's message go, and how is it sent
— and is added to ``_BACKENDS`` plus the ``backend`` valid set below.
"""

from __future__ import annotations

import contextlib
import logging
import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from friendchip.stages.base import StageResult, is_disabled

from . import _discord, _email, _telegram
from ._common import (
    IntroMessage,
    LiveProbe,
    ProbeCheck,
    StageMessage,
    _build_stage_message,
    _dedupe_existing,
    _experiment_topic_name,
    _notif_section,
    _resolve_source_dir,
    _TopicRouting,
    describe_http_error,
)
from ._discord import DEFAULT_WEBHOOK_ENV
from ._email import DEFAULT_PASSWORD_ENV, DEFAULT_USER_ENV
from ._switches import notify_switch
from ._telegram import (
    _TOPIC_CREATE_TIMEOUT,
    DEFAULT_CHAT_ID_ENV,
    DEFAULT_TOKEN_ENV,
    _html,
    fetch_telegram_updates,
)

log = logging.getLogger(__name__)

#: The selectable backends. ``none`` is a real choice, not an absence: it turns
#: notifications off without clearing anyone's credentials.
BACKENDS = ("telegram", "discord", "email", "none")
DEFAULT_BACKEND = "telegram"

#: Backends that actually send, in a fixed order so a run's messages arrive in a
#: predictable sequence rather than dict order.
_SENDING_BACKENDS = ("telegram", "discord", "email")

__all__ = [
    # `_TOPIC_CREATE_TIMEOUT` and `_html` are private but re-exported on purpose:
    # they were importable from `friendchip.notify` before the module became a
    # package, and the notify suite still reaches for them by that name.
    "_TOPIC_CREATE_TIMEOUT",
    "_html",
    "BACKENDS",
    "DEFAULT_BACKEND",
    "DEFAULT_CHAT_ID_ENV",
    "DEFAULT_PASSWORD_ENV",
    "DEFAULT_TOKEN_ENV",
    "DEFAULT_USER_ENV",
    "DEFAULT_WEBHOOK_ENV",
    "IntroMessage",
    "StageMessage",
    "ensure_experiment_topic",
    "fetch_telegram_updates",
    "active_backends",
    "backend_enabled",
    "missing_credentials_reason",
    "missing_credentials_reasons",
    "backends_sending_without_login",
    "notify_stage_result",
    "probe_backends",
    "LiveProbe",
    "ProbeCheck",
    "resolve_backend",
    "resolve_backends",
]


def resolve_backends(notif: Mapping[str, Any]) -> list[str]:
    """Return the selected backend names, in ``_SENDING_BACKENDS`` order.

    ``notifications.backend`` is a name **or** a list of names. Every entry goes
    through ``_resolve_choice`` — the one door for an enumerated config scalar —
    so a blank value is silently the default while an actual typo warns naming
    the valid set, instead of silently disabling every notification.

    ``none`` anywhere in the list means off: it is a deliberate "send nothing",
    and reading it as one option among several would let a stale entry re-enable
    a service the user switched off. So does an EMPTY list: it is what the webapp
    saves with no service ticked, and reading it as the default made notifications
    impossible to turn off there. Only the empty list itself is off;
    an absent, null or blank value, or a blank entry in a list, is the default.

    Args:
        notif: The config's ``notifications`` section; ``backend`` is read (a
            name, a list of names, or blank for the default).
    """
    # Local import: `runners._helpers` pulls in numpy, and `friendchip.notify` is on
    # the path of every CLI command. On the lab's cluster login node `import numpy`
    # raises (CPU predates the x86-64-v2 baseline), which would break `status`
    # and `generate-slurm` there. `_email` does the same.
    from friendchip.runners._helpers import _resolve_choice

    raw = notif.get("backend")
    if isinstance(raw, (list, tuple)) and not raw:
        return []
    names = raw if isinstance(raw, (list, tuple)) else [raw]
    resolved: list[str] = []
    for name in names:
        choice = _resolve_choice(
            name, BACKENDS, DEFAULT_BACKEND, setting="notifications.backend"
        )
        if choice == "none":
            return []
        if choice not in resolved:
            resolved.append(choice)
    return [b for b in _SENDING_BACKENDS if b in resolved]


def resolve_backend(notif: Mapping[str, Any]) -> str:
    """The first selected backend, or ``none``.

    Kept because the CLI and the webapp both ask "which service is this config
    set to?" for a single-valued answer (a help message, a dropdown). Prefer
    `resolve_backends` anywhere the answer drives *sending*.

    Args:
        notif: The config's ``notifications`` section (see ``resolve_backends``).
    """
    selected = resolve_backends(notif)
    return selected[0] if selected else "none"


_MODULES = {
    _telegram.NAME: _telegram,
    _discord.NAME: _discord,
    _email.NAME: _email,
}


def active_backends(config: Mapping[str, Any]) -> list[str]:
    """Selected AND enabled backend names — the ones that will actually send.

    Args:
        config: The experiment config; only its ``notifications`` section is
            read.
    """
    notif = _notif_section(config)
    return [b for b in resolve_backends(notif) if _MODULES[b].enabled(notif)]


def backend_enabled(config: Mapping[str, Any]) -> tuple[str, bool]:
    """Return ``(backend_name, is_enabled)`` for this config.

    Single-valued for the callers that want one answer (the CLI's messages). With
    several backends selected it reports the first; `active_backends` is the
    honest question once fan-out is in play.

    Args:
        config: The experiment config; only its ``notifications`` section is
            read.
    """
    notif = _notif_section(config)
    backend = resolve_backend(notif)
    if backend == "none":
        return backend, False
    return backend, _MODULES[backend].enabled(notif)


def missing_credentials_reason(config: Mapping[str, Any]) -> str:
    """Say what a selected, enabled backend is still missing (or "").

    With several selected, every incomplete one is named: reporting only the
    first would send someone to fix one service while a second stays silent.

    Args:
        config: The experiment config; only its ``notifications`` section is
            read.
    """
    reasons = missing_credentials_reasons(config)
    if not reasons:
        return ""
    if len(reasons) == 1:
        return next(iter(reasons.values()))
    return "; ".join(f"{name}: {why}" for name, why in reasons.items())


def missing_credentials_reasons(config: Mapping[str, Any]) -> dict[str, str]:
    """``{backend: reason}`` for every selected+enabled backend that cannot send.

    Structured, not a sentence, because two callers want different things: the
    CLI prints it, and the stage path warns once per backend. Empty when every
    active backend is fully configured. One reason does not stop the send: a
    backend in `backends_sending_without_login` still sends, without a login.

    Args:
        config: The experiment config; only its ``notifications`` section is
            read.
    """
    notif = _notif_section(config)
    out: dict[str, str] = {}
    for name in active_backends(config):
        why = _MODULES[name].missing_credentials_reason(notif)
        if why:
            out[name] = why
    return out


def backends_sending_without_login(config: Mapping[str, Any]) -> frozenset[str]:
    """The selected+enabled backends whose named reason does not stop the send.

    Only email can be here: an SMTP username with no password is named by
    `missing_credentials_reasons`, yet the mail still goes to the relay without
    a login. Both callers of the reasons read this to say so instead of
    "nothing sent". Never under ``email_transport: sendmail``.

    Args:
        config: The experiment config; only its ``notifications`` section is
            read.
    """
    if _email.NAME in active_backends(config) and _email.sends_without_login(
        _notif_section(config)
    ):
        return frozenset({_email.NAME})
    return frozenset()


def ensure_experiment_topic(config: Mapping[str, Any]) -> int | str | None:
    """Pre-create (and cache) the per-experiment thread at a calm moment.

    Call this at the *start* of a stage, before the heavy compute, so the first
    stage notification doesn't have to create the thread right as the stage
    finishes — when the box is saturated and a create request can time out,
    silently dropping the experiment into the channel root. Once the sidecar is
    cached, ``notify_stage_result`` reuses it with no network call.

    With several backends selected, EVERY one is pre-created — each keeps its own
    sidecar, so they do not collide — and the first id is returned for the
    callers that want a single value. The id is an ``int`` under Telegram, a
    snowflake ``str`` under Discord and a root ``Message-ID`` under email;
    callers treat it as opaque.

    Never raises — a failure here just leaves the lazy create path to retry at
    notify time, so a flaky pre-create never blocks a stage.

    **Silent inside a SLURM array task**, for the same reason
    ``notify_stage_result`` is: ``slurm.py`` launches one registry stage call per
    array task, and this runs unconditionally before ``runner.run``. On a run that
    starts directly at an array stage, every task finds the sidecar missing and
    every task creates a thread — the duplicate-thread outcome the once-per-
    experiment contract exists to prevent, and suppressing the per-task *result*
    notification did not touch it. The reporter job
    (``summarise_array_job``) is a single process, and its ``notify_stage_result``
    creates the thread lazily, so nothing is lost by not pre-creating here.

    Args:
        config: The experiment config: its ``notifications`` section picks the
            backends, and its source directory is where each backend's thread
            sidecar and the creation lock live.
    """
    if _is_slurm_array_task():
        log.debug(
            "Inside SLURM array task %s — not pre-creating the notification "
            "thread; the reporter job creates it once.",
            os.environ.get("SLURM_ARRAY_TASK_ID"),
        )
        return None
    first: int | str | None = None
    try:
        notif = _notif_section(config)
        backends = active_backends(config)
        _warn_unconfigured(config)
        # One creator per experiment. The three backends each do
        # read-sidecar -> remote create -> save_json_atomic, and atomic
        # REPLACEMENT keeps the file from tearing without serialising the
        # transaction: two concurrent stage invocations both see no sidecar, both
        # create, and the last writer decides where later stages go while the
        # other thread is orphaned. The lock is per experiment directory, so
        # unrelated experiments never wait on each other, and every backend
        # re-checks its own cache inside it.
        with _experiment_creation_lock(config):
            for name in backends:
                try:
                    thread = _ensure_one_topic(config, notif, name)
                except Exception:
                    log.debug("Pre-creating the %s thread failed.", name, exc_info=True)
                    continue
                if first is None:
                    first = thread
    except Exception:
        log.debug(
            "Pre-creating the notification thread failed; will retry at notify time.",
            exc_info=True,
        )
    return first


#: How long a stage waits for another process's thread creation before giving up
#: and creating its own. Generous relative to one API round-trip (a create is
#: sub-second) and short relative to a stage, because the failure this bounds —
#: a lock file left by a killed process — must not stall every later stage.
_CREATE_LOCK_TIMEOUT_S = 30.0
#: A lock older than this is treated as abandoned. Same reasoning: a crash
#: between create and release must not make the experiment permanently
#: un-notifiable.
_CREATE_LOCK_STALE_S = 120.0


@contextlib.contextmanager
def _experiment_creation_lock(config: Mapping[str, Any]):
    """Serialise thread creation for ONE experiment across processes.

    ``O_CREAT | O_EXCL`` rather than ``flock``: the experiment directory is
    routinely a CIFS share, where advisory locking is unreliable, and an
    exclusive create is the one primitive that is atomic there.

    Degrades to running WITHOUT the lock rather than blocking — on timeout, on a
    stale lock, and when there is no source directory to put one in. That is the
    right trade for a notification: the worst case without the lock is the
    duplicate thread this exists to prevent, while the worst case of waiting
    forever is a stalled stage. Never raises.
    """
    source = _resolve_source_dir(config)
    if source is None:
        yield
        return
    lock_path = source / ".friendchip" / "notify-thread.lock"
    held = False
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + _CREATE_LOCK_TIMEOUT_S
        while True:
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                held = True
                break
            except FileExistsError:
                with contextlib.suppress(OSError):
                    # WALL CLOCK here, not `monotonic`: `st_mtime` is epoch
                    # seconds, and the two are not comparable — `monotonic` counts
                    # from an arbitrary origin (boot on Linux), so the difference
                    # is large and NEGATIVE and no lock is ever stale. The symptom
                    # is not an error: every caller simply waits out the full
                    # timeout and then proceeds unlocked, which looks like it
                    # works. The waiting loop below keeps `monotonic`, which is
                    # correct for a duration.
                    if time.time() - lock_path.stat().st_mtime > _CREATE_LOCK_STALE_S:
                        # Left by a process that died holding it. Remove and retry
                        # once; if we lose that race the next loop simply waits.
                        log.debug("Removing a stale notify thread lock at %s", lock_path)
                        lock_path.unlink()
                        continue
                if time.monotonic() >= deadline:
                    log.debug(
                        "Timed out waiting for the notify thread lock at %s; "
                        "proceeding without it.", lock_path,
                    )
                    break
                time.sleep(0.2)
            except OSError:
                log.debug("Could not take the notify thread lock.", exc_info=True)
                break
    except Exception:
        log.debug("Notify thread lock unavailable; proceeding.", exc_info=True)
    try:
        yield
    finally:
        if held:
            with contextlib.suppress(OSError):
                lock_path.unlink()


def _ensure_one_topic(
    config: Mapping[str, Any], notif: Mapping[str, Any], backend: str
) -> int | str | None:
    if backend == _discord.NAME:
        if not notify_switch(notif, "discord_threads", default=False):
            return None
        webhook = _discord.credentials(notif)
        if not webhook:
            return None
        thread_id, _routing = _discord.resolve_topic_routing(config, notif, webhook)
        return thread_id
    if backend == _email.NAME:
        target = _email.credentials(notif)
        if target is None:
            return None
        return _email.resolve_thread_root(config, notif, target)
    if not notify_switch(notif, "telegram_topics", default=False):
        return None
    token, chat_id = _telegram.credentials(notif)
    if not chat_id or not token:
        return None
    thread_id_int, _routing = _telegram.resolve_topic_routing(
        config, notif, token, chat_id
    )
    return thread_id_int


def probe_backends(config: Mapping[str, Any]) -> dict[str, LiveProbe]:
    """Ask each selected+enabled backend's real endpoint whether it works.

    The half a mock cannot cover: unit tests patch ``urlopen`` and verify the payload
    built, not what the other end accepts. Reached from
    ``friendchip notify test``; not a unit test and never to become one.
    Each backend is probed independently, so one dead endpoint hides no other's verdict.

    Args:
        config: The experiment config; its ``notifications`` section picks the
            backends, and each probe receives the whole config. This contacts the
            real services.
    """
    notif = _notif_section(config)
    probes = {
        _telegram.NAME: _telegram.probe,
        _discord.NAME: _discord.probe,
        _email.NAME: _email.probe,
    }
    results: dict[str, LiveProbe] = {}
    for name in active_backends(config):
        try:
            results[name] = probes[name](config, notif)
        except Exception as exc:
            # A probe that raises has told us something real; record it as a
            # failed CHECK rather than dropping the backend from the report,
            # which would read as "not selected".
            log.debug("%s probe raised.", name, exc_info=True)
            results[name] = LiveProbe(
                name, [ProbeCheck("probe ran", False, f"{type(exc).__name__}: {exc}")]
            )
    return results


def _is_slurm_array_task() -> bool:
    """Is this process one task of a SLURM job array?

    ``SLURM_ARRAY_TASK_ID`` is set by SLURM only for array tasks — a serial job,
    the reporter job, and every workstation run leave it unset, so no escape
    hatch is needed for the reporter. Read at call time rather than at import so
    a test can set it.
    """
    return bool(os.environ.get("SLURM_ARRAY_TASK_ID", "").strip())


def notify_stage_result(
    config: Mapping[str, Any],
    result: StageResult,
    *,
    plot_paths: list[Path] | None = None,
) -> None:
    """Send a completed-stage notification to every selected+enabled backend. Never raises.

    Existing PNGs in *plot_paths* are attached, de-duplicated by resolved path and
    batched per backend. Each send is guarded separately, so one backend's failure
    never suppresses another. Silent inside a SLURM array task: the per-stage summary
    comes from the ``afterany`` reporter job (``slurm.summarise_array_job``),
    and silent for a stage the config switched off (`is_disabled`).

    Args:
        config: The experiment config: ``notifications`` picks the backends, and
            the rest names the experiment in the message and locates the thread
            sidecars.
        result: The finished stage's result, summarised into the message.
        plot_paths: Figures to attach; paths that do not exist are skipped and
            duplicates dropped. None attaches nothing.
    """
    if _is_slurm_array_task():
        log.debug(
            "Inside SLURM array task %s — the per-stage reporter job sends this "
            "stage's summary; suppressing the per-task notification.",
            os.environ.get("SLURM_ARRAY_TASK_ID"),
        )
        return
    if is_disabled(result.details):
        # A stage the config switched off did nothing: the pipeline runs the
        # optical-flow stages on every experiment, and three "disabled" messages
        # per run would bury the ones that matter.
        log.debug("%s is disabled in the config; no notification.", result.stage)
        return
    try:
        notif = _notif_section(config)
        backends = active_backends(config)
        if not backends:
            return

        _warn_unconfigured(config)
        message = _build_stage_message(config, result)
        plots = _dedupe_existing(plot_paths)
        details = result.details if isinstance(result.details, Mapping) else {}

        senders = {
            _telegram.NAME: _notify_telegram,
            _discord.NAME: _notify_discord,
            _email.NAME: _notify_email,
        }
        # The same lock as the pre-create path. This is the LAZY create — reached
        # whenever pre-creation was skipped or failed — so it has the identical
        # cache-miss race, and taking the lock in only one of the two places
        # would leave the window open. It is per experiment and
        # degrades to running unlocked, so a slow send never stalls another
        # experiment's stage.
        with _experiment_creation_lock(config):
            for name in backends:
                try:
                    if name == _telegram.NAME:
                        _notify_telegram(
                            config, notif, message, plots,
                            stage_name=str(result.stage),
                            message_details=details,
                        )
                    else:
                        senders[name](config, notif, message, plots)
                except Exception as exc:
                    # The REASON goes in the line itself: the traceback alone says
                    # "HTTP Error 400: Bad Request", while the vendor's body names
                    # the cause exactly.
                    log.warning(
                        "%s notification failed (%s); stage result is unaffected.",
                        name.capitalize(),
                        describe_http_error(exc),
                        exc_info=True,
                    )
    except Exception:
        log.warning(
            "Notification failed; stage result is unaffected.", exc_info=True
        )


#: Backends already warned about in this process, so a run with twenty stages
#: does not print the same "no SMTP host" line twenty times.
_warned: set[str] = set()


def _warn_unconfigured(config: Mapping[str, Any]) -> None:
    """Warn ONCE per backend that is selected and enabled but cannot send.

    The reason this exists: `missing_credentials_reason` produced exactly the
    right sentence and had a single caller — `friendchip notify test` — so the
    run path dropped every message at `log.debug` and a user went hours with no
    notifications and nothing anywhere saying why. A permanent, local,
    config-level fault is not the transient network failure the never-raise
    contract is about; it will drop every message of every stage until someone
    edits a file, and it should say so the first time.
    """
    without_login = backends_sending_without_login(config)
    for name, why in missing_credentials_reasons(config).items():
        if name in _warned:
            continue
        _warned.add(name)
        if name in without_login:
            # The mail still goes out, so "nothing will be sent" would be false.
            log.warning(
                "%s notifications are sent without a login: %s. "
                "A relay that requires a login will refuse them.",
                name.capitalize(), why,
            )
            continue
        log.warning(
            "%s notifications are enabled but not configured: %s. "
            "Nothing will be sent through %s until that is fixed.",
            name.capitalize(), why, name,
        )


def _queued_movies(details: Mapping[str, Any]) -> list[Path]:
    """The movies a result names for the Telegram outbox (``notification_movies``).

    Only the movies side tool names any, and only outside test mode: its raw
    ``Movies/PosNN_<range>.mp4``, the one kind sent automatically (user,
    2026-11-15). Existing files only, de-duplicated like the figures.
    """
    raw = details.get("notification_movies") if isinstance(details, Mapping) else None
    if not isinstance(raw, (list, tuple)):
        return []
    return _dedupe_existing([Path(p) for p in raw if isinstance(p, (str, Path))])


def _notify_telegram(
    config: Mapping[str, Any],
    notif: Mapping[str, Any],
    message: StageMessage,
    plots: list[Path],
    *,
    stage_name: str = "",
    message_details: Mapping[str, Any] | None = None,
) -> None:
    token, chat_id = _telegram.credentials(notif)
    if not chat_id:
        return
    if not token:
        log.debug("Telegram token not configured; skipping notification.")
        return
    movies = _queued_movies(message_details or {})
    if movies:
        # A stage that names movies (the movies side tool) is QUEUED, never sent
        # from here: no network call at all, the record lands in milliseconds and
        # `friendchip notify send` uploads it. The stage's text rides
        # in the record, ahead of the album.
        from . import outbox

        outbox.enqueue(
            config,
            stage=stage_name,
            title=_experiment_topic_name(config),
            text_html=_telegram.render_stage(message),
            movies=movies,
        )
        return
    thread_id, routing = _telegram.resolve_topic_routing(config, notif, token, chat_id)
    if routing is _TopicRouting.SKIP:
        # Topics requested but the topic id couldn't be resolved transiently —
        # don't misfile into General (that's the "both topic and General"
        # duplication). The pre-create caches the topic for the next stage.
        log.debug("Telegram topic unresolved (transient); skipping this notification.")
        return
    _telegram.send(
        _telegram.render_stage(message),
        plots,
        token=token,
        chat_id=chat_id,
        thread_id=thread_id,
    )


def _notify_discord(
    config: Mapping[str, Any],
    notif: Mapping[str, Any],
    message: StageMessage,
    plots: list[Path],
) -> None:
    webhook = _discord.credentials(notif)
    if not webhook:
        log.debug("Discord webhook URL not configured; skipping notification.")
        return
    thread_id, routing = _discord.resolve_topic_routing(config, notif, webhook)
    if routing is _TopicRouting.SKIP:
        log.debug("Discord thread unresolved (transient); skipping this notification.")
        return
    _discord.send(
        _discord.render_stage(message),
        plots,
        webhook_url=webhook,
        thread_id=thread_id,
    )


def _notify_email(
    config: Mapping[str, Any],
    notif: Mapping[str, Any],
    message: StageMessage,
    plots: list[Path],
) -> None:
    target = _email.credentials(notif)
    if target is None:
        log.debug("SMTP relay not configured; skipping notification.")
        return
    # No _TopicRouting here on purpose (see `_email`'s docstring): an unresolved
    # root costs threading, not delivery, so there is no SKIP state to model —
    # the mail goes out either way.
    root = _email.resolve_thread_root(config, notif, target)
    _email.send(
        _email.render_stage(message),
        plots,
        target=target,
        subject=_email.subject_for(config, message),
        root_message_id=root,
    )
