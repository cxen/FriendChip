"""The email notification backend: the one sink whose payload stays in-house.

Threading is a root ``Message-ID`` cached in ``.friendchip/email_thread.json`` and
referenced via ``In-Reply-To``/``References``; ``_TopicRouting`` is not ported. A
relay's ``250`` is submission, never delivery, so nothing here reports "delivered".
``smtp`` opens a socket; ``sendmail`` pipes to the local MTA and needs no host, port
or credential (a relay may refuse every socket client). Port 465 is implicit TLS
(``SMTP_SSL``) and ignores ``smtp_starttls``. TLS AUTHENTICATES the relay: every
session goes through ``_open_session`` so delivery and the probe share one
security policy.
"""

from __future__ import annotations

import contextlib
import logging
import os
import smtplib
import ssl
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr, formatdate, getaddresses, make_msgid
from pathlib import Path
from typing import Any

from ._common import (
    IntroMessage,
    LiveProbe,
    ProbeCheck,
    StageMessage,
    _env_name,
    _experiment_topic_name,
    _resolve_source_dir,
)
from ._switches import notify_switch

log = logging.getLogger(__name__)

NAME = "email"

#: How the message reaches the MTA. ``smtp`` (default, unchanged behaviour) or
#: ``sendmail`` — see the module docstring for the site that forces the latter.
TRANSPORTS = ("smtp", "sendmail")
DEFAULT_TRANSPORT = "smtp"
DEFAULT_SENDMAIL_PATH = "/usr/sbin/sendmail"
DEFAULT_USER_ENV = "FRIENDCHIP_SMTP_USER"
DEFAULT_PASSWORD_ENV = "FRIENDCHIP_SMTP_PASSWORD"
DEFAULT_PORT = 587
#: Total attachment budget per mail. Relays commonly cap a message at 10-25 MB —
#: TIGHTER than Telegram's 50 MB — and a plot-heavy stage can exceed it, so the
#: budget is enforced here and the shortfall is NAMED in the body rather than
#: discovered as a relay rejection.
DEFAULT_MAX_ATTACHMENT_MB = 20.0
#: Implicit-TLS port (IANA "submissions"). starttls does not apply on it.
_SMTPS_PORT = 465
_SMTP_TIMEOUT = 20
#: Rough size of one attachment part's own MIME headers (Content-Type,
#: Content-Transfer-Encoding, Content-Disposition with a filename, boundary).
#: Part of the encoded-size estimate; `send` measures the real message anyway.
_PART_HEADER_BYTES = 300


@dataclass(frozen=True)
class EmailTarget:
    """Everything needed to hand one message to a relay."""

    transport: str
    host: str
    port: int
    starttls: bool
    sender: str
    sendmail_path: str = DEFAULT_SENDMAIL_PATH
    recipients: list[str] = field(default_factory=list)
    username: str = ""
    password: str = ""
    max_attachment_bytes: int = int(DEFAULT_MAX_ATTACHMENT_MB * 1024 * 1024)
    #: PEM bundle of trust roots for the relay's certificate. Empty = the system
    #: store. An institutional relay with a private CA names its bundle here; it
    #: is the supported way to trust one, because there is deliberately no
    #: "skip verification" switch (that is the defect this field replaced).
    ca_bundle: str = ""

    @property
    def implicit_tls(self) -> bool:
        return self.port == _SMTPS_PORT

    @property
    def pipes_to_binary(self) -> bool:
        return self.transport == "sendmail"


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


def _addresses(raw: Any) -> list[str]:
    """Parse one or many recipients into a list of addresses.

    Accepts a list or a single string holding comma/semicolon-separated
    addresses, because a text input is what the webapp offers and a user
    reasonably types ``a@x, b@y``. ``getaddresses`` handles display names, so
    ``Name <a@x>`` survives.
    """
    if isinstance(raw, (list, tuple)):
        items = [str(v) for v in raw]
    else:
        items = [str(raw or "").replace(";", ",")]
    return [addr for _name, addr in getaddresses(items) if addr.strip()]


def enabled(notif: Mapping[str, Any]) -> bool:
    return notify_switch(notif, "email_enabled", default=False)


def credentials(notif: Mapping[str, Any]) -> EmailTarget | None:
    """Resolve the relay target, or ``None`` when it is not configured.

    The password is env-only and never read from config: it follows the
    ``telegram_bot_token_env`` precedent, not the ``telegram_chat_id`` one, so a
    copied experiment directory can never carry it.
    """
    from friendchip.runners._helpers import _resolve_choice

    transport = _resolve_choice(
        notif.get("email_transport"),
        TRANSPORTS,
        DEFAULT_TRANSPORT,
        setting="notifications.email_transport",
    )
    host = str(notif.get("smtp_host") or "").strip()
    sender = str(notif.get("email_from") or "").strip()
    recipients = _addresses(notif.get("email_to"))
    # A host is required for `smtp` and MEANINGLESS for `sendmail`: the binary
    # hands the message to the local MTA, so demanding one would refuse a
    # perfectly working configuration.
    if not sender or not recipients or (transport == "smtp" and not host):
        return None

    raw_port = notif.get("smtp_port")
    try:
        port = int(raw_port) if raw_port is not None else DEFAULT_PORT
    except (TypeError, ValueError):
        port = DEFAULT_PORT

    user_env = _env_name(notif, "smtp_user_env", DEFAULT_USER_ENV)
    pass_env = _env_name(notif, "smtp_password_env", DEFAULT_PASSWORD_ENV)

    raw_cap = notif.get("email_max_attachment_mb")
    try:
        cap_mb = float(raw_cap) if raw_cap is not None else DEFAULT_MAX_ATTACHMENT_MB
    except (TypeError, ValueError):
        cap_mb = DEFAULT_MAX_ATTACHMENT_MB

    # A sendmail transport whose binary is absent cannot send, and saying so HERE
    # is what keeps it in the "not configured" class rather than the "raised an
    # exception" one. Without this, `subprocess.run` raises FileNotFoundError
    # once per stage and the never-raise guard logs a full traceback for a
    # permanent, local, config-level fault — noise that hides real failures.
    if transport == "sendmail" and not _sendmail_usable(notif):
        return None

    return EmailTarget(
        transport=transport,
        sendmail_path=_sendmail_path(notif),
        host=host,
        port=port,
        # An explicit False is a real choice; absent or null is on, and so is a
        # value that is not a switch (named once): reading it as off would send
        # the credentials unencrypted.
        starttls=notify_switch(notif, "smtp_starttls", default=True, invalid=True),
        sender=sender,
        recipients=recipients,
        username=os.environ.get(user_env, "").strip(),
        password=os.environ.get(pass_env, "").strip(),
        max_attachment_bytes=int(max(0.0, cap_mb) * 1024 * 1024),
        ca_bundle=str(notif.get("smtp_ca_bundle") or "").strip(),
    )


def _sendmail_path(notif: Mapping[str, Any]) -> str:
    return str(notif.get("sendmail_path") or "").strip() or DEFAULT_SENDMAIL_PATH


def _sendmail_usable(notif: Mapping[str, Any]) -> bool:
    """Is there an executable MTA binary at the configured path?

    Checked rather than assumed because it is genuinely absent on ordinary
    workstations — this box has no `/usr/sbin/sendmail` and no listening MTA,
    while the cluster's compute nodes have both. The same config therefore works
    in one place and cannot work in the other, which is an argument for selecting
    several backends rather than one.
    """
    path = _sendmail_path(notif)
    return os.path.isfile(path) and os.access(path, os.X_OK)


def missing_credentials_reason(notif: Mapping[str, Any]) -> str:
    from friendchip.runners._helpers import _resolve_choice

    transport = _resolve_choice(
        notif.get("email_transport"),
        TRANSPORTS,
        DEFAULT_TRANSPORT,
        setting="notifications.email_transport",
    )
    if transport == "smtp" and not str(notif.get("smtp_host") or "").strip():
        return "no SMTP host (set notifications.smtp_host)"
    if transport == "sendmail" and not _sendmail_usable(notif):
        return (
            f"no MTA binary at {_sendmail_path(notif)} (this machine cannot send "
            "mail locally — set notifications.sendmail_path, switch "
            'notifications.email_transport to "smtp", or select a different '
            "backend for runs on this machine)"
        )
    if not str(notif.get("email_from") or "").strip():
        return (
            "no From address (set notifications.email_from to an address the "
            "relay is willing to originate)"
        )
    if not _addresses(notif.get("email_to")):
        return "no recipient (set notifications.email_to)"
    if sends_without_login(notif):
        pass_env = _env_name(notif, "smtp_password_env", DEFAULT_PASSWORD_ENV)
        return f"SMTP username set but no password (set ${pass_env})"
    return ""


def sends_without_login(notif: Mapping[str, Any]) -> bool:
    """Is the mail sent without a login because a username has no password?

    The one reason `missing_credentials_reason` names that does not stop the
    mail: the session logs in only with both a username and a password, so the
    message still goes to the relay, unauthenticated. Never true under the
    ``sendmail`` transport, which uses no login at all.

    Args:
        notif: The config's ``notifications`` section.
    """
    target = credentials(notif)
    return (
        target is not None
        and not target.pipes_to_binary
        and bool(target.username)
        and not target.password
    )


# ---------------------------------------------------------------------------
# Rendering (plain text)
# ---------------------------------------------------------------------------


def render_stage(message: StageMessage) -> str:
    """Render the stage notification as plain text.

    Plain text, not HTML: it renders identically in every client, and there is no
    markup to escape — the class of defect that puts a literal ``<b>`` in a
    channel cannot occur. Line order matches the other backends (params before
    paths) so the three are readable side by side.
    """
    lines = [message.header, message.status]
    if message.body:
        lines.append("")
        lines.append(message.body)
    if message.params:
        lines.append("")
        lines.append("Parameters")
        lines.extend(f"  - {label}: {value}" for label, value in message.params)
    if message.paths:
        lines.append("")
        lines.append("Output")
        lines.extend(f"  - {label}: {path_str}" for label, path_str in message.paths)
    return "\n".join(lines)


def render_intro(intro: IntroMessage) -> str:
    """Render the one-time experiment intro as plain text."""
    lines = [intro.title, "=" * len(intro.title)]
    lines.extend(f"  - {label}: {value}" for label, value, _code in intro.fields)
    lines.append("")
    lines.append(intro.timestamp)
    return "\n".join(lines)


def subject_for(config: Mapping[str, Any], message: StageMessage) -> str:
    """``[FriendChip] <experiment> — <stage line>``.

    The prefix is stable across every mail of one experiment on purpose: clients
    that thread on References use the header, and the ones that still thread on
    subject need the constant prefix to group the run at all.
    """
    name = _experiment_topic_name(config)
    # `message.header` is already "FriendChip — <stage>[ — <experiment>]"; the
    # subject carries the experiment in its prefix, so strip the redundant lead.
    tail = message.header.removeprefix("FriendChip — ").strip()
    return f"[FriendChip] {name} — {tail}: {message.status}"


# ---------------------------------------------------------------------------
# Threading
# ---------------------------------------------------------------------------


def resolve_thread_root(
    config: Mapping[str, Any], notif: Mapping[str, Any], target: EmailTarget
) -> str | None:
    """Return the cached per-experiment root ``Message-ID``, minting it once.

    On a cache miss this mints the id, caches it beside the experiment and sends
    the one-time intro mail *as* that message — so the root of the thread is a
    real message and every later stage mail replies to something that exists.
    Some clients will not thread against a phantom parent.

    ``None`` when threading is off or the experiment directory cannot be located
    (nowhere to cache it, so every mail would mint a new root and thread nothing).
    Never raises: unthreaded mail is a cosmetic loss, and a stage outcome must
    not depend on it.
    """
    if not notify_switch(notif, "email_threads", default=False):
        return None
    source_dir = _resolve_source_dir(config)
    if source_dir is None:
        return None
    sidecar = source_dir / ".friendchip" / "email_thread.json"

    import json

    try:
        cached = json.loads(sidecar.read_text())
        root = str(cached.get("root_message_id") or "").strip()
        # Keyed by recipient set: mail sent to a different audience must not
        # reply into a thread they never received the root of.
        if root and cached.get("recipients") == sorted(target.recipients):
            return root
    except (OSError, ValueError, TypeError):
        pass

    domain = target.sender.rpartition("@")[2] or None
    root = make_msgid(idstring="friendchip", domain=domain)
    try:
        from friendchip.config.store import save_json_atomic

        save_json_atomic(
            sidecar,
            {
                "root_message_id": root,
                "recipients": sorted(target.recipients),
                "name": _experiment_topic_name(config),
            },
        )
    except Exception:
        log.debug("Could not cache the email thread root.", exc_info=True)
        return None
    send_intro(config, target, root)
    return root


def send_intro(
    config: Mapping[str, Any], target: EmailTarget, root_message_id: str
) -> None:
    """Send the thread-root mail once, carrying the experiment's details.

    Best-effort by contract: the root id is already cached, so a failure here
    costs the intro and leaves threading intact for every later stage.
    """
    from ._common import _build_intro_message

    try:
        name = _experiment_topic_name(config)
        message = _compose(
            target,
            subject=f"[FriendChip] {name} — new experiment",
            body=render_intro(_build_intro_message(config)),
            message_id=root_message_id,
        )
        _deliver(target, message)
    except Exception:
        log.debug("Could not send the email thread intro.", exc_info=True)


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------


def _compose(
    target: EmailTarget,
    *,
    subject: str,
    body: str,
    message_id: str,
    in_reply_to: str | None = None,
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = formataddr(("FriendChip", target.sender))
    message["To"] = ", ".join(target.recipients)
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = message_id
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
        message["References"] = in_reply_to
    message.set_content(body)
    return message


def _encoded_size(raw_bytes: int) -> int:
    """Bytes a ``raw_bytes`` payload occupies once MIME-encoded.

    ``EmailMessage.set_bytes_content`` defaults to base64, which is 4 bytes per 3
    plus a line break every 76 characters, on top of the part's own headers. The
    budget used to sum the RAW sizes, so a 20 MiB budget composed a >27 MiB mail
    and a 25 MB relay rejected it — taking the stage summary with it, which is
    the one thing the budget exists to protect.
    """
    b64 = -(-raw_bytes // 3) * 4  # ceil(n/3) * 4
    newlines = -(-b64 // 76)  # one break per 76-char line
    return b64 + newlines + _PART_HEADER_BYTES


def _split_by_budget(
    plots: list[Path], budget_bytes: int
) -> tuple[list[tuple[Path, bytes]], list[Path]]:
    """Split plots into ``(fits, does_not_fit)`` against a total-size budget.

    A relay's cap is on the WHOLE message and is smaller than either chat
    vendor's per-file limit (often 10-25 MB against Telegram's 50), and exceeding
    it rejects the mail outright — so the stage summary would be lost along with
    the figures. Deciding here, before the message is composed, is what lets the
    body name the ones left behind.

    The budget is spent in TRANSPORT bytes, not raw ones: see ``_encoded_size``.
    This is a close estimate, and ``send`` measures the composed message and
    drops further attachments if the estimate was still optimistic — an estimate
    governs selection, the measurement binds.
    """
    used = 0
    fits: list[tuple[Path, bytes]] = []
    skipped: list[Path] = []
    for plot in plots:
        try:
            data = plot.read_bytes()
        except OSError:
            skipped.append(plot)
            continue
        cost = _encoded_size(len(data))
        if used + cost > budget_bytes:
            skipped.append(plot)
            continue
        fits.append((plot, data))
        used += cost
    return fits, skipped


def _deliver(target: EmailTarget, message: EmailMessage) -> None:
    """Hand one composed message to the MTA, by the configured transport.

    Note what a clean return means either way: the MTA ACCEPTED the message. It
    is not evidence of delivery — an SPF/DMARC failure is applied at the
    receiving end, silently, and is invisible from here.
    """
    if target.pipes_to_binary:
        _deliver_via_sendmail(target, message)
        return
    _deliver_via_smtp(target, message)


def _deliver_via_sendmail(target: EmailTarget, message: EmailMessage) -> None:
    """Pipe the message to the local MTA binary.

    ``-t`` reads the recipients from the headers (so To/Cc need not be repeated
    on the command line, and no address of ours reaches a shell) and ``-i`` stops
    a lone ``.`` line in the body from truncating the message. The ENVELOPE
    sender is set by the binary to the invoking Unix user and is not ours to
    choose — which matters because SPF/DMARC is evaluated against the envelope,
    not against the ``From:`` header this backend writes.
    """
    try:
        result = subprocess.run(
            [target.sendmail_path, "-t", "-i"],
            input=message.as_bytes(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=_SMTP_TIMEOUT,
            check=False,
        )
    except FileNotFoundError as exc:
        # `credentials()` screens this out, so reaching here means the binary
        # vanished between the check and the send. Re-raised as a sentence
        # rather than a bare errno, because the caller only logs it.
        raise OSError(
            f"no MTA binary at {target.sendmail_path} — cannot send mail from "
            "this machine"
        ) from exc
    if result.returncode != 0:
        raise OSError(
            f"{target.sendmail_path} exited {result.returncode}: "
            f"{result.stdout.decode(errors='replace').strip() or '(no output)'}"
        )


def _tls_context(target: EmailTarget) -> ssl.SSLContext:
    """The TLS policy for this relay: verified certificate AND hostname.

    ``smtplib`` passes ``None`` to ``ssl._create_stdlib_context()`` when no context
    is given, which is ``_create_unverified_context`` — ``verify_mode=CERT_NONE``,
    ``check_hostname=False`` (measured on the installed CPython 3.14). TLS then
    encrypts the connection without authenticating the peer, so an active
    interceptor can present any certificate, collect the SMTP credentials and
    receive the experiment summaries and figures this backend exists to keep
    in-house. ``create_default_context`` is the opposite default on both counts.

    ``ca_bundle`` adds an institutional root; it does not relax anything.
    """
    if target.ca_bundle:
        return ssl.create_default_context(cafile=target.ca_bundle)
    return ssl.create_default_context()


def _open_session(target: EmailTarget) -> smtplib.SMTP:
    """Open one authenticated-relay session — the ONE door for both callers.

    Delivery and the probe had a copy each, so a security policy fixed in one was
    still absent from the other; the probe is exactly where a bad certificate
    should be named, so the copies had to go.
    """
    context = _tls_context(target)
    if target.implicit_tls:
        client: smtplib.SMTP = smtplib.SMTP_SSL(
            target.host, target.port, timeout=_SMTP_TIMEOUT, context=context
        )
    else:
        client = smtplib.SMTP(target.host, target.port, timeout=_SMTP_TIMEOUT)
    return client


def _start_session(target: EmailTarget, client: smtplib.SMTP) -> None:
    """Upgrade to TLS where configured, then authenticate."""
    if target.starttls and not target.implicit_tls:
        client.starttls(context=_tls_context(target))
        client.ehlo()
    if target.username and target.password:
        client.login(target.username, target.password)


def _deliver_via_smtp(target: EmailTarget, message: EmailMessage) -> None:
    client = _open_session(target)
    try:
        _start_session(target, client)
        client.send_message(message)
    finally:
        try:
            client.quit()
        except Exception:  # noqa: BLE001 - cleanup
            client.close()


def _build_message(
    target: EmailTarget,
    *,
    text: str,
    fits: list[tuple[Path, bytes]],
    skipped: list[Path],
    subject: str,
    root_message_id: str | None,
) -> EmailMessage:
    body = text
    if skipped:
        # Named, never silent: a figure that did not travel is reported with the
        # path it can be read from, which is the whole point of the budget.
        listed = "\n".join(f"  - {p}" for p in skipped)
        budget_mb = target.max_attachment_bytes / 1024 / 1024
        body = (
            f"{text}\n\n{len(skipped)} figure(s) exceeded the {budget_mb:.0f} MB "
            f"attachment budget and were not attached:\n{listed}"
        )
    domain = target.sender.rpartition("@")[2] or None
    message = _compose(
        target,
        subject=subject,
        body=body,
        message_id=make_msgid(idstring="friendchip", domain=domain),
        in_reply_to=root_message_id,
    )
    for plot, data in fits:
        message.add_attachment(
            data, maintype="image", subtype="png", filename=plot.name
        )
    return message


def send(
    text: str,
    plots: list[Path],
    *,
    target: EmailTarget,
    subject: str,
    root_message_id: str | None,
) -> None:
    """Send one stage mail, with the plots that fit inside the size budget.

    The budget is on the SERIALIZED message, because that is what the relay caps.
    ``_split_by_budget`` selects against an encoded-size estimate; this then
    measures the composed message and drops the largest remaining attachment
    until it fits, recomposing each time. The summary is never what gets dropped
    — a mail with no figures still carries the result and the paths, and a
    rejected mail carries nothing.
    """
    fits, skipped = _split_by_budget(plots, target.max_attachment_bytes)
    message = _build_message(
        target,
        text=text,
        fits=fits,
        skipped=skipped,
        subject=subject,
        root_message_id=root_message_id,
    )
    # The estimate can still be beaten by headers, a long body or a part header
    # wider than the reserve, so the composed size is what binds. Largest first:
    # dropping the biggest attachment is the fewest drops to get under the cap.
    while fits and len(message.as_bytes()) > target.max_attachment_bytes:
        biggest = max(range(len(fits)), key=lambda i: len(fits[i][1]))
        skipped.append(fits.pop(biggest)[0])
        message = _build_message(
            target,
            text=text,
            fits=fits,
            skipped=skipped,
            subject=subject,
            root_message_id=root_message_id,
        )
    _deliver(target, message)


# ---------------------------------------------------------------------------
# Live probe
# ---------------------------------------------------------------------------


def probe(config: Mapping[str, Any], notif: Mapping[str, Any]) -> LiveProbe:
    """Ask the relay whether it will accept mail from us. Never raises.

    Email's blind spot is not a WAF, it is that **a relay's 250 acknowledges
    SUBMISSION and not delivery**: a `From` the relay will not originate fails
    SPF/DMARC at the receiving end, silently, with no bounce. Nothing local can
    close that gap, so this probe does the two things that CAN be checked from
    here and states plainly that the third cannot be.

    ``RCPT TO`` without ``DATA`` is the useful trick: it makes the relay commit to
    an answer on the envelope — is this sender allowed to relay, does this
    recipient exist — without delivering anything. That is exactly the check that
    would have named `454 Relay access denied` on the lab's cluster frontend before a
    stage went looking for it.
    """
    target = credentials(notif)
    if target is None:
        return LiveProbe(NAME, skipped=missing_credentials_reason(notif))

    checks: list[ProbeCheck] = []
    if target.pipes_to_binary:
        # A local pipe has no conversation to have. The binary's presence is the
        # whole of what is checkable, and `credentials()` already refuses when it
        # is absent — so reaching here means it is there.
        checks.append(
            ProbeCheck(
                "sendmail binary present",
                True,
                f"{target.sendmail_path} (submission is local; the MTA queues "
                "asynchronously, so acceptance here is not delivery either)",
            )
        )
        return LiveProbe(NAME, checks)

    try:
        client = _open_session(target)
    except ssl.SSLCertVerificationError as exc:
        # Named separately because it is a DIFFERENT fault from an unreachable
        # relay and has a different remedy: the relay answered, its certificate
        # did not check out. Naming it "unreachable" would send a reader looking
        # at firewalls for a trust-store problem.
        return LiveProbe(
            NAME,
            [
                ProbeCheck(
                    "relay certificate trusted",
                    False,
                    f"{target.host}:{target.port}: {exc}. The relay's certificate is "
                    "not signed by a trusted root, or does not name this host. Put an "
                    "institution's CA in notifications.smtp_ca_bundle; the check "
                    "cannot be turned off.",
                )
            ],
        )
    except Exception as exc:  # noqa: BLE001 - probe
        return LiveProbe(
            NAME,
            [
                ProbeCheck(
                    "relay reachable",
                    False,
                    f"{target.host}:{target.port}: {type(exc).__name__}: {exc}. "
                    "An open port that never speaks SMTP looks the same as a closed "
                    "service.",
                )
            ],
        )
    try:
        checks.append(
            ProbeCheck("relay reachable", True, f"{target.host}:{target.port}")
        )
        try:
            _start_session(target, client)
            checks.append(
                ProbeCheck("session established", True, "STARTTLS/auth as configured")
            )
        except ssl.SSLCertVerificationError as exc:
            checks.append(
                ProbeCheck(
                    "relay certificate trusted",
                    False,
                    f"{exc}. The STARTTLS certificate is not signed by a trusted root "
                    "or does not name this host; an institutional CA goes in "
                    "notifications.smtp_ca_bundle.",
                )
            )
            return LiveProbe(NAME, checks)
        except Exception as exc:  # noqa: BLE001 - probe
            checks.append(
                ProbeCheck("session established", False, f"{type(exc).__name__}: {exc}")
            )
            return LiveProbe(NAME, checks)

        # The envelope, without DATA — the relay commits to an answer and nothing
        # is delivered.
        try:
            client.mail(target.sender)
            code, detail = client.rcpt(
                target.recipients[0] if target.recipients else ""
            )
            text = (
                detail.decode(errors="replace").strip()
                if isinstance(detail, bytes)
                else str(detail)
            )
            ok = 200 <= code < 300
            checks.append(
                ProbeCheck(
                    "relay accepts this sender and recipient",
                    ok,
                    f"{code} {text}"
                    + (
                        ""
                        if ok
                        else " — this is the answer a stage would get. A 454/550 here names "
                        "the fault now rather than at 03:00."
                    ),
                )
            )
        except Exception as exc:  # noqa: BLE001 - probe
            checks.append(
                ProbeCheck(
                    "relay accepts this sender and recipient",
                    False,
                    f"{type(exc).__name__}: {exc}",
                )
            )
        finally:
            with contextlib.suppress(Exception):
                client.rset()
    finally:
        try:
            client.quit()
        except Exception:  # noqa: BLE001 - cleanup
            client.close()
    return LiveProbe(NAME, checks)
