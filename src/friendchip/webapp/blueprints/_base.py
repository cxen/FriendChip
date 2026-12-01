"""Shared blueprint plumbing.

The per-topic blueprints are thin HTTP shells: they parse the request, call a
service-layer helper in :mod:`friendchip.webapp.server`, and serialise the
result. The mutable :class:`~friendchip.webapp.server.ServerState` they all
operate on is attached to the Flask app at create-app time and fetched here via
``current_app`` so the views stay free of closures.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from flask import current_app

if TYPE_CHECKING:
    from friendchip.webapp.server import ServerState

# Flask extension key under which create_flask_app stores the live ServerState.
STATE_KEY = "server_state"


def current_state() -> ServerState:
    """Return the ServerState bound to the active Flask app."""
    return current_app.extensions[STATE_KEY]
