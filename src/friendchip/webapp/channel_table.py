"""The Bio2TIFF page's channel table: one row per channel the file holds.

A row carries both things the page asks about a channel, its name and whether it
is exported, and they save together because they are not independent: the
selection is a list of NAMES (``channels.selected``), so typing a name decides what
a channel can be selected as. Saved apart, a typed name reached the config and the
selection never heard of it, and the export ran without that channel.

The selection follows the CLI's contract (`select_declared_channels`): a channel
nobody could name was never offered, so naming it selects it; a channel someone
unticks stays unticked, through re-scans and renames.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from friendchip.image.channels import (
    ChannelNaming,
    declared_channel_names,
    newly_named_channels,
    raw_channel_family,
)
from friendchip.runners._helpers import name_list
from friendchip.webapp.settings_patches import _NotASwitch, _payload_switch


def _section(config: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    section = config.get(name)
    return section if isinstance(section, Mapping) else {}


def _scanned_raw_channels(config: Mapping[str, Any]) -> list[str]:
    raws = _section(config, "bio2tiff").get("detected_raw_channels")
    return name_list(raws) if isinstance(raws, list) else []


def _selected(config: Mapping[str, Any]) -> list[str]:
    selected = _section(config, "channels").get("selected")
    return name_list(selected) if isinstance(selected, list) else []


def _naming_inputs(config: Mapping[str, Any]) -> Any:
    # Lazy: this one pulls in the factor tables, which the webapp's import does not need.
    from friendchip.runners._helpers import channel_naming_inputs

    return channel_naming_inputs(config)


def _source_text(naming: ChannelNaming, i: int) -> str:
    """How row ``i`` got its name, or why it has none, in the page's words."""
    source = naming.sources[i]
    if source == "declared":
        return "Typed here"
    if source == "phase":
        return "Brightfield"
    if source == "sheet":
        family = raw_channel_family(naming.raw_names[i])
        return f"Sample sheet ({family})" if family else "Sample sheet"
    if source == "folder":
        return "Folder of an earlier export. Type it here to keep it"
    reason = naming.reasons[i]
    return f"Not exported: {reason}" if reason else "Not exported: no name"


def channel_rows(config: Mapping[str, Any]) -> dict[str, Any]:
    """What the table draws, from the config alone (no raw file is opened).

    ``scanned`` is False on a config scanned before the raw names were recorded:
    the page then shows the selection and asks for a scan. ``orphans`` are selected
    names no channel of the scanned file carries; they stay selected (the scan reads
    one reference file) and the page says so.

    Args:
        config: The experiment config; ``bio2tiff.detected_raw_channels``,
            ``channels.selected`` and ``acquisition.channel_names`` are read, plus
            what channel naming reads (the sample sheet under the source
            directory). Not modified.
    """
    raws = _scanned_raw_channels(config)
    selected = _selected(config)
    if not raws:
        return {"scanned": False, "rows": [], "orphans": [], "selected": selected}
    declared = declared_channel_names(config)
    naming = _naming_inputs(config).name(raws)
    chosen = {s.casefold() for s in selected}
    rows: list[dict[str, Any]] = []
    for i, raw in enumerate(naming.raw_names):
        name = naming.labels[i]
        rows.append(
            {
                "raw": raw,
                "name": name,
                "typed": declared.get(raw.strip(), ""),
                "source": naming.sources[i],
                "status": _source_text(naming, i),
                "exported": bool(name) and name.casefold() in chosen,
            }
        )
    in_file = {r.strip() for r in raws}
    for raw, name in declared.items():
        if raw not in in_file:
            # A name for a channel the scanned file does not have: shown, so it
            # can be cleared, but it names nothing to export.
            rows.append(
                {
                    "raw": raw,
                    "name": None,
                    "typed": name,
                    "source": None,
                    "status": "Not in the scanned file",
                    "exported": False,
                    "absent": True,
                }
            )
    labels = {lab.casefold() for lab in naming.labels if lab}
    return {
        "scanned": True,
        "rows": rows,
        "orphans": [s for s in selected if s.casefold() not in labels],
        "selected": selected,
    }


def _names_of(naming: ChannelNaming) -> list[str]:
    return [lab for lab in naming.labels if lab]


def _unnamed_of(naming: ChannelNaming) -> list[str]:
    return [
        r for r, lab in zip(naming.raw_names, naming.labels, strict=True) if not lab
    ]


def channel_scan_patch(
    config: Mapping[str, Any], scanned: Iterable[Any]
) -> dict[str, Any]:
    """What a scan of these raw channels does to the config.

    A first scan selects every channel it can name. A re-scan keeps the selection
    the user made and adds only what was never offered: a channel the scan could not
    name that can now be named (`newly_named_channels`). A config with no raw record
    has no such list, so there the channels with a typed name are the ones added:
    the webapp saved a typed name without selecting it.

    Args:
        config: The experiment config as it stands before the scan (read only);
            its selection, typed names and earlier scan record decide what is
            added.
        scanned: The raw channel names the scan found, in file order.
    """
    raws = name_list(scanned)
    naming = _naming_inputs(config).name(raws)
    selected = _selected(config)
    if not selected:
        selected = _names_of(naming)
    elif _scanned_raw_channels(config):
        selected = [
            *selected,
            *(lab for _, lab in newly_named_channels(config, naming)),
        ]
    else:
        chosen = {s.casefold() for s in selected}
        selected = [
            *selected,
            *(
                lab
                for lab, source in zip(naming.labels, naming.sources, strict=True)
                if lab and source == "declared" and lab.casefold() not in chosen
            ),
        ]
    return {
        "channels": {"selected": selected},
        "bio2tiff": {
            "detected_channels": _names_of(naming),
            "detected_raw_channels": raws,
            "unnamed_raw_channels": _unnamed_of(naming),
        },
    }


def channel_edit_patch(
    config: Mapping[str, Any], edits: Any
) -> tuple[dict[str, Any] | None, str]:
    """Apply edited rows, ``[{"raw", "name"?, "export"?}]``, to the stored state.

    Only the rows edited, never the whole table as drawn: Pipeline Settings writes
    ``channels.selected`` too, and a tab's old picture must not undo it.

    Args:
        config: The experiment config (read only); it must hold a scan record
            (``bio2tiff.detected_raw_channels``), else the edit is refused.
        edits: The request body: a list of rows, each ``{"raw": <raw name>}``
            with an optional ``"name"`` (blank clears the typed name) and an
            optional ``"export"`` bool (null is absent; anything but a JSON
            bool refuses the whole edit). A row naming a raw channel that is
            neither scanned nor typed is ignored. Anything not a list is refused
            with a message.
    """
    raws = _scanned_raw_channels(config)
    if not raws:
        return None, "Scan the source files before editing channels."
    if not isinstance(edits, list):
        return None, "Expected edits as a list of rows."
    declared = declared_channel_names(config)
    known = {r.strip() for r in raws} | set(declared)
    wanted: dict[str, bool] = {}
    for edit in edits:
        if not isinstance(edit, Mapping):
            continue
        raw = str(edit.get("raw") or "").strip()
        if raw not in known:
            continue
        if "name" in edit:
            name = str(edit.get("name") or "").strip()
            if name:
                declared[raw] = name
            else:
                declared.pop(raw, None)
        # A null export is an absent one; anything but a JSON bool is refused,
        # as every other checkbox save is: bool("false") ticked it.
        if edit.get("export") is not None:
            try:
                wanted[raw] = _payload_switch(edit, "export", False, f"Export of {raw}")
            except _NotASwitch as exc:
                return None, str(exc)

    inputs = _naming_inputs(config)
    before = inputs.name(raws)
    after = replace(inputs, declared=tuple(sorted(declared.items()))).name(raws)
    selected = _selected(config)
    chosen = {s.casefold() for s in selected}
    kept: list[str] = []
    for raw, old, new in zip(raws, before.labels, after.labels, strict=True):
        if not new:
            continue
        # No name before = never selectable, so being named is what selects it.
        was_on = old is None or old.casefold() in chosen
        if wanted.get(raw.strip(), was_on):
            kept.append(new)
    # A selected name no channel carried, before or after: not this table's to drop.
    theirs = {lab.casefold() for lab in (*before.labels, *after.labels) if lab}
    kept += [s for s in selected if s.casefold() not in theirs]
    if not kept:
        return None, "Export at least one channel."
    return {
        "acquisition": {
            # A list: the patch deep-merges maps, so a map could not lose a row.
            "channel_names": [{"raw": r, "name": n} for r, n in declared.items()],
        },
        "channels": {"selected": kept},
        "bio2tiff": {
            "detected_channels": _names_of(after),
            "unnamed_raw_channels": _unnamed_of(after),
        },
    }, ""
