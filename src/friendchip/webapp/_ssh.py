"""Where the browser should point, when the CLI is being driven over SSH.

Stdlib only, and deliberately its own module: ``cli/main.py`` needs these two
env-reading functions for the ``friendchip explore`` hint, and importing them from
``webapp/server.py`` dragged numpy/cv2/skimage onto every CLI command, which cannot
import on the cluster login node. ``server`` re-exports both names.
"""

from __future__ import annotations

import os
import socket


def is_ssh_session() -> bool:
    """True when running inside an SSH session.

    Both the config webapp and the marimo launch commands bind ``0.0.0.0`` in this
    case so the UI is reachable from the client without a ``ssh -L`` port-forward.
    """
    return bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_CLIENT"))


def ssh_server_host() -> str:
    """The address a remote browser should use to reach a server on this host.

    Uses the server IP the SSH client connected to (field 3 of ``SSH_CONNECTION``),
    falling back to the hostname then ``localhost``. Shared by the webapp URL and the
    ``friendchip explore`` marimo launch hint so both report the same address.
    """
    ssh_connection = os.environ.get("SSH_CONNECTION", "")
    parts = ssh_connection.split()
    server_ip = parts[2] if len(parts) >= 3 else ""
    if not server_ip:
        try:
            server_ip = socket.gethostname()
        except OSError:
            server_ip = "localhost"
    return server_ip
