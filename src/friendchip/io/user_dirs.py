"""FriendChip's per-user directory, and what the installer records in it.

``user_config_dir`` holds what belongs to a person, not an experiment: the
Telegram login session, and ``installed_tools.txt``, the tools the installer
itself installed (``uv``, ``marimo``), one name per line. ``install.sh`` spells
the same path rule in bash; the maintainers' tests hold the two to one answer.
"""

from __future__ import annotations

import os
from pathlib import Path

#: The record of the tools ``install.sh`` installed, in :func:`user_config_dir`.
INSTALLED_TOOLS_NAME = "installed_tools.txt"


def user_config_dir() -> Path:
    """FriendChip's per-user directory: ``$XDG_CONFIG_HOME/friendchip``, else
    ``~/.config/friendchip`` (an empty or blank ``XDG_CONFIG_HOME`` counts as unset)."""
    base = os.environ.get("XDG_CONFIG_HOME", "").strip()
    root = Path(base) if base else Path.home() / ".config"
    return root / "friendchip"


def installed_tools() -> set[str]:
    """The tools the installer recorded as installed by it; empty when there is no
    record (an install made before the record existed, or none at all)."""
    try:
        text = (user_config_dir() / INSTALLED_TOOLS_NAME).read_text(encoding="utf-8")
    except OSError:
        return set()
    return {line.strip() for line in text.splitlines() if line.strip()}
