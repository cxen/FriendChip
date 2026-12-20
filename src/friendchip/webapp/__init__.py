"""The Flask config webapp.

The names below are imported only when they are first used (`__getattr__`, PEP 562). Do
not replace this with a top-level ``from .server import ...``; a test holds it.

`webapp.server` imports the runners, and with them numpy, OpenCV and skimage.
`cli/main.py` imports this package for `is_ssh_session`, so every command would load
them, also `status`, `validate`, `generate-slurm` and `plan`, which need none of them.

On some machines they cannot be loaded at all. The login node of a cluster can have a
CPU older than the one numpy is built for, and `import numpy` then raises. Those
commands have to run there.

`from friendchip.webapp import run_config_webapp` works as usual.
"""

# The login node was on the lab's cluster.
from __future__ import annotations

from typing import Any

__all__ = [
    "is_ssh_session",
    "run_config_webapp",
    "ssh_server_host",
    "start_config_server",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from friendchip.webapp import server

        return getattr(server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(__all__)
