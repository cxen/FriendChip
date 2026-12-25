"""Flask blueprints for the FriendChip config webapp.

Each module groups one topic's routes (URL rules unchanged from the former
inline ``create_flask_app`` closures). They are thin HTTP shells over the
service layer in :mod:`friendchip.webapp.server`; shared mutable state is
fetched via :func:`._base.current_state`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from friendchip.webapp.blueprints import (
    bio2tiff,
    core,
    crop,
    fs,
    movies,
    segmentation,
    settings,
    staging,
    tracking,
)

if TYPE_CHECKING:
    from flask import Flask

_BLUEPRINTS = (
    core.bp,
    fs.bp,
    bio2tiff.bp,
    movies.bp,
    crop.bp,
    tracking.bp,
    segmentation.bp,
    settings.bp,
    staging.bp,
)

# Endpoints reachable without a Bearer token. ``static`` is Flask's built-in
# static handler; ``core.root`` serves index.html.
PUBLIC_ENDPOINTS = frozenset({"core.root", "static"})

# Endpoints loaded by the browser in contexts that cannot send custom headers
# (EventSource, img.src) — they accept the token as a ``?token=`` query param.
# ``tracking.api_tracking_frame_png`` is fetched as an <img> by the Tracking
# Viewer, so it must authenticate by query token like the crop image endpoint.
QUERY_TOKEN_ENDPOINTS = frozenset(
    {"core.api_events", "crop.api_crop_image", "tracking.api_tracking_frame_png"}
)


def register_blueprints(app: Flask) -> None:
    """Add every page and request of the webapp to the application.

    Args:
        app: The Flask application.
    """
    for bp in _BLUEPRINTS:
        app.register_blueprint(bp)
