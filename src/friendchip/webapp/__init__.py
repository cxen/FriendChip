"""The Flask config webapp.

**The re-exports below are resolved LAZILY, and that is load-bearing.**
`webapp.server` imports `runners._helpers`, which imports `imaging`, which
imports numpy, cv2 and skimage. `cli/main.py` imports this package at module
scope for `is_ssh_session`, so an eager re-export put the whole imaging stack on
the import path of *every* CLI command — including `status`, `validate`,
`generate-slurm` and `plan`, none of which need an array library to read JSON and
write two shell scripts.

That is not merely wasteful. On a cluster login node with an older CPU
`import numpy` RAISES:

    RuntimeError: NumPy was built with baseline optimizations: (X86_V2) but your
    machine doesn't support: (X86_V2)

— the frontend's CPU predates the x86-64-v2 baseline conda-forge builds against,
while the compute nodes do not. So the read-only half of the CLI was unrunnable
on exactly the machine a person would naturally run it from, and the workaround
was to submit a batch job to ask what a config said.

`__getattr__` (PEP 562) keeps the import surface identical — `from
friendchip.webapp import run_config_webapp` still works, and still starts the
server — while deferring the cost to the first *use*. Do not "tidy" this back
into a top-level `from .server import ...`; there is a test.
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
