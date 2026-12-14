"""Shared blueprint plumbing.

The per-topic blueprints are thin HTTP shells: they parse the request, call a
service-layer helper in :mod:`friendchip.webapp.server`, and serialise the
result. The mutable :class:`~friendchip.webapp.server.ServerState` they all
operate on is attached to the Flask app at create-app time and fetched here via
``current_app`` so the views stay free of closures.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from flask import current_app, request

if TYPE_CHECKING:
    from friendchip.webapp.server import ServerState

# Flask extension key under which create_flask_app stores the live ServerState.
STATE_KEY = "server_state"


def current_state() -> ServerState:
    """Return the ServerState bound to the active Flask app."""
    return current_app.extensions[STATE_KEY]


def json_object() -> tuple[dict[str, Any], str]:
    """The request's JSON body as an object, or ``{}`` and why it is refused.

    The one door every view reads its body through. No body (or one that does
    not parse) reads as an empty object; a body that parses to anything but an
    object (a list, a string, a number) made ``payload.get`` raise, a 500 with
    no word. The reason names what was sent, and
    that nothing was done; each view returns it as its own 400 before it reads
    or writes anything.
    """
    body = request.get_json(silent=True)
    if body is None:
        return {}, ""
    if isinstance(body, dict):
        return body, ""
    return {}, (
        f"The request body is a {type(body).__name__}, not a JSON object: "
        "nothing was done."
    )
