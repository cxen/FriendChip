"""The notification senders' read of their true/false keys.

A sender must never raise (`notify_stage_result` is called at the end of every
stage), so where a stage refuses a quoted switch, a sender names it once in the
log and reads it as off: a quoted ``"false"`` used to be read as on through
`bool()` and sent where the user had switched it off.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def notify_switch(
    notif: Mapping[str, Any], key: str, *, default: bool, invalid: bool = False
) -> bool:
    """``notifications.<key>`` as a bool, through `config_switch`, never raising.

    Args:
        notif: The config's ``notifications`` section.
        key: The switch, a key of that section (``"telegram_topics"``).
        default: The value for an absent or null key, as the sender read it
            before (an absent key reads off where the sender tested
            ``notif.get(key)``).
        invalid: The value for anything but a JSON true or false, after one
            warning naming it; off, except where off is the unsafe reading
            (``smtp_starttls``).
    """
    # The package door, imported here as `_resolve_choice` is: the
    # submodule it reaches imports no numpy.
    from friendchip.runners._helpers import config_switch

    return config_switch(
        {"notifications": notif},
        f"notifications.{key}",
        default=default,
        invalid=invalid,
    )
