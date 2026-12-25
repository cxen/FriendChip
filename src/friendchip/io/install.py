"""Where this FriendChip is installed, and the one way to spell a ``pixi run`` on it.

An install can be **shared**: one copy on a machine, owned by one account and read by
every other (``install.sh --shared <dir>``). An account that cannot write the
checkout cannot use a plain ``pixi run`` on it: pixi waits for the environment's install
lock and fails, and with ``--as-is`` alone the command runs and *then* pixi exits 1,
because it cannot record the task in ``.pixi/task-cache-v0``, which would report every
finished stage as failed. ``--as-is`` (change nothing: no solve, no install) with ``-x``
(run the executable, not the pixi task of the same name) is the form that works, so
every command FriendChip builds for pixi goes through :func:`pixi_run_argv`.

Standard library only: the config store and the CLI import it on every start.
"""

from __future__ import annotations

import os
from pathlib import Path

#: What ``pixi run`` needs on an install this account cannot write.
AS_IS_FLAGS = ("--as-is", "-x")


def checkout_root() -> Path:
    """The repository the running FriendChip was imported from."""
    return Path(__file__).resolve().parents[3]


def is_read_only(root: Path) -> bool:
    """Whether this account cannot write the environments of the install at ``root``.

    A ``root`` that does not exist is not read-only: nothing is known about it.

    Args:
        root: The checkout, the directory holding ``pixi.toml``.
    """
    for directory in (root / ".pixi", root):
        if directory.is_dir():
            return not os.access(directory, os.W_OK)
    return False


def owner_name(path: Path) -> str:
    """The account that owns ``path``, by name, else its numeric id, else "its owner".

    Args:
        path: A file or directory.
    """
    try:
        uid = path.stat().st_uid
    except OSError:
        return "its owner"
    try:
        import pwd

        return pwd.getpwuid(uid).pw_name
    except (ImportError, KeyError):
        return str(uid)


def shared_prefix(root: Path) -> Path | None:
    """The directory ``install.sh --shared`` was given, when ``root`` is its checkout.

    That install holds its own pixi and launcher beside the checkout
    (``<prefix>/bin/pixi``, ``<prefix>/bin/friendchip``); ``None`` for any other.

    Args:
        root: The checkout.
    """
    prefix = root.parent
    both = all((prefix / "bin" / name).is_file() for name in ("pixi", "friendchip"))
    return prefix if both else None


def pixi_run_flags(manifest: Path | None) -> tuple[str, ...]:
    """:data:`AS_IS_FLAGS` when ``manifest``'s install is read-only here, else nothing.

    Args:
        manifest: The install's ``pixi.toml``; ``None`` when pixi is to find it.
    """
    if manifest is None or not is_read_only(manifest.parent):
        return ()
    return AS_IS_FLAGS


def pixi_run_argv(
    manifest: Path | None, env: str, *command: str, as_is: bool = False
) -> list[str]:
    """The ``pixi run`` command line that runs ``command`` in ``env``.

    Args:
        manifest: The install's ``pixi.toml``; ``None`` leaves pixi to find it.
        env: The pixi environment.
        *command: The program and its arguments.
        as_is: Run in the environment as it is installed, never solving or installing
            first, on an install this account can write too.
    """
    argv = ["pixi", "run", *(AS_IS_FLAGS if as_is else pixi_run_flags(manifest))]
    if manifest is not None:
        argv += ["--manifest-path", str(manifest)]
    return [*argv, "-e", env, *command]
