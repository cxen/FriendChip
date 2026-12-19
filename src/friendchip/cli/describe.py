"""`friendchip describe --json`: the tool's own description, derived.

An agent driving FriendChip (the plugin skill, a later MCP server) asks the CLI
what exists instead of reading a list someone wrote down, because a written list
goes stale and this one cannot: every section is read from the registry it
describes.

- ``stages``: the stage registry (``STAGES``) with each stage's env, its place in
  ``run_pipeline.sh`` / ``reanalyse`` order, its upstream directory and the stages
  it reads (``STAGE_CONSUMES``), the stages it reads only under a setting
  (``reads_when``: upstream to the setting, ``CONDITIONAL_CONSUMES``) and where
  it writes (``output_root``, declared on the registry entry and held to the
  runner's own constants by a test).
- ``commands``: the argparse tree, so a flag added to the parser is described.
- ``config_keys``: every leaf of ``default_config()`` with its default, and the
  ``help`` entries that explain it.
- ``parameter_help``: the webapp's ``PARAM_HELP`` text as plain text, keyed by
  the webapp CONTROL it explains: what it does (``text``) and why it is there
  (``why``), with the ``config_keys`` that control writes.
  The join is the ``data-config-key`` attribute beside each ``data-param-help``
  button in ``index.html`` — declared there, never read out of Python.
- ``layout``: the scope / split naming constants.

Reads no experiment and imports no runner: it must stay cheap enough to run first.
"""

from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path
from typing import Any

#: Bumped when a field is renamed, removed or changes meaning; adding one does not.
DESCRIBE_JSON_SCHEMA = "friendchip.describe/1"

_PARAM_HELP_JS = Path(__file__).resolve().parents[1] / "webapp" / "static" / "js" / "param-help.js"
_INDEX_HTML = Path(__file__).resolve().parents[1] / "webapp" / "templates" / "index.html"
#: A help button and the config keys it explains, in either attribute order.
_BUTTON_RE = re.compile(r"<button\b[^>]*>")
_ATTR_RE = re.compile(r'\b(data-param-help|data-config-key)="([^"]*)"')
_ENTRY_RE = re.compile(r'"([\w-]+)":\s*\{\s*icon:\s*"(ic-[\w-]+)"\s*,')
# One JS double-quoted string literal (escapes kept for json.loads to decode).
_JS_STRING = r'"(?:[^"\\]|\\.)*"'
_FIELD_RE = re.compile(
    rf"\s*(title|body|why)\s*:\s*({_JS_STRING}(?:\s*\+\s*{_JS_STRING})*)\s*,?", re.S
)
_TAG_RE = re.compile(r"<[^>]+>")


def _js_concat(source: str) -> str:
    """Decode ``"a" + "b"`` (JS double-quoted literals) to ``"ab"``."""
    parts = re.findall(_JS_STRING, source)
    # JSON shares JS's double-quoted escapes except \' — normalise that one.
    return "".join(json.loads(p.replace("\\'", "'")) for p in parts)


def _plain(text: str) -> str:
    return " ".join(html.unescape(_TAG_RE.sub("", text)).split())


def help_config_keys(html_path: Path = _INDEX_HTML) -> dict[str, list[str]]:
    """``{help key: [config key, …]}`` from each button's ``data-config-key``.

    A key on several buttons gets the union, in first-seen order; a button whose
    control writes no config key declares ``data-config-key=""``.

    Args:
        html_path: The webapp page to scan for ``data-param-help`` buttons; defaults
            to the packaged ``webapp/templates/index.html``.
    """
    out: dict[str, list[str]] = {}
    for button in _BUTTON_RE.findall(html_path.read_text(encoding="utf-8")):
        attrs = dict(_ATTR_RE.findall(button))
        if "data-param-help" not in attrs:
            continue
        keys = out.setdefault(attrs["data-param-help"], [])
        for key in attrs.get("data-config-key", "").split():
            if key not in keys:
                keys.append(key)
    return out


def parameter_help(
    js_path: Path = _PARAM_HELP_JS, html_path: Path = _INDEX_HTML
) -> list[dict[str, Any]]:
    """Every ``PARAM_HELP`` entry as ``{key, icon, title, text, why, config_keys}``.

    Tags are stripped from ``title`` and ``text``. ``why`` is the entry's
    plain-text reason the setting exists, whitespace collapsed; ``""`` for an
    entry without one.

    Args:
        js_path: The ``PARAM_HELP`` source to parse; defaults to the packaged
            ``webapp/static/js/param-help.js``.
        html_path: The page whose buttons give the ``config_keys`` join
            (`help_config_keys`); defaults to the packaged ``index.html``.
    """
    source = js_path.read_text(encoding="utf-8")
    joins = help_config_keys(html_path)
    entries: list[dict[str, Any]] = []
    for match in _ENTRY_RE.finditer(source):
        fields: dict[str, str] = {}
        pos = match.end()
        while (field := _FIELD_RE.match(source, pos)) is not None:
            fields[field.group(1)] = _js_concat(field.group(2))
            pos = field.end()
        entries.append({
            "key": match.group(1),
            "icon": match.group(2),
            "title": _plain(fields.get("title", "")),
            "text": _plain(fields.get("body", "")),
            # Plain text by the help file's contract, so no tag is stripped.
            "why": " ".join(fields.get("why", "").split()),
            "config_keys": joins.get(match.group(1), []),
        })
    return entries


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list | tuple):
        return "array"
    return "object"


def config_keys() -> list[dict[str, Any]]:
    """Every leaf of ``default_config()`` as ``{key, default, type, help}``.

    A leaf is a non-dict value or an EMPTY dict (a section whose keys the user
    supplies, such as a per-position map). ``help`` names the parameter-help
    entries whose control writes that key, or a section holding it.
    """
    from friendchip.config.store import default_config

    by_key: dict[str, list[str]] = {}
    for help_key, keys in help_config_keys().items():
        for key in keys:
            by_key.setdefault(key, []).append(help_key)
    out: list[dict[str, Any]] = []

    def _walk(node: Any, prefix: str) -> None:
        if isinstance(node, dict) and node:
            for key, value in node.items():
                _walk(value, f"{prefix}.{key}" if prefix else str(key))
            return
        parts = prefix.split(".")
        helps = [
            h for i in range(len(parts), 0, -1)
            for h in by_key.get(".".join(parts[:i]), [])
        ]
        out.append({
            "key": prefix, "default": node, "type": _json_type(node),
            "help": list(dict.fromkeys(helps)),
        })

    _walk(default_config(), "")
    return out


def stages() -> list[dict[str, Any]]:
    from friendchip.config.store import (
        GROWTH_ANALYSIS_STAGE_ORDER,
        PIPELINE_STAGE_ORDER,
    )
    from friendchip.stages.registry import STAGES
    from friendchip.stages.reports import CONDITIONAL_CONSUMES, STAGE_CONSUMES

    pipeline = [stage for _env, stage in PIPELINE_STAGE_ORDER]
    reanalyse = [stage for _env, stage in GROWTH_ANALYSIS_STAGE_ORDER]
    return [
        {
            "name": name,
            "title": d.title,
            "env": d.env,
            "config_section": d.section,
            "upstream_path": d.upstream_path,
            "output_root": d.output_root or None,
            "reads": list(STAGE_CONSUMES.get(name, ())),
            # A read a setting turns on: upstream -> the setting.
            "reads_when": dict(CONDITIONAL_CONSUMES.get(name, {})),
            # 1-based; null when the stage is not in that sequence.
            "pipeline_position": pipeline.index(name) + 1 if name in pipeline else None,
            "reanalyse_position": (
                reanalyse.index(name) + 1 if name in reanalyse else None
            ),
            "run": f"pixi run -e {d.env} friendchip {name} --config <experiment>/friendchip_config.json",
        }
        for name, d in STAGES.items()
    ]


def _argument(action: argparse.Action) -> dict[str, Any]:
    default = action.default
    if default is argparse.SUPPRESS or isinstance(default, Path):
        default = None if default is argparse.SUPPRESS else str(default)
    return {
        "flags": list(action.option_strings) or [action.dest],
        "help": action.help if action.help is not argparse.SUPPRESS else None,
        "required": bool(action.required),
        "choices": list(action.choices) if action.choices else None,
        "default": default,
        "takes_value": action.nargs != 0,
    }


def commands(parser: argparse.ArgumentParser) -> list[dict[str, Any]]:
    sub = next(
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    )
    helps = {a.dest: a.help for a in sub._choices_actions}
    return [
        {
            "name": name,
            "help": helps.get(name),
            "arguments": [
                _argument(a) for a in p._actions
                if not isinstance(a, argparse._HelpAction)
            ],
        }
        for name, p in sub.choices.items()
    ]


def layout() -> dict[str, Any]:
    from friendchip.config.store import DEFAULT_CONFIG_FILENAME, default_config
    from friendchip.io import scopes, splits
    from friendchip.runners._helpers.scope import ANALYSIS_DIR_NAME

    distances = default_config()["growth_radius_analysis"]["distances_microns"]

    return {
        "config_file": f"<experiment>/{DEFAULT_CONFIG_FILENAME}",
        "analysis_root": f"<experiment>/{ANALYSIS_DIR_NAME}",
        "scoped_output": "<analysis_root>/<scope>/<analysis>/<split>/<name>_<scope>_<split>.<ext>",
        "whole_chamber_scope": scopes.WHOLE_CHAMBER,
        # Named through the scope door (io/scopes.py), at the default distances:
        # the one place a scope name may be spelled.
        "interface_scopes": {
            family: [scopes.interface_scope(r, both=both) for r in distances]
            for family, both in (
                (scopes.FAMILY_INTERFACE, False),
                (scopes.FAMILY_INTERFACE_BOTH, True),
            )
        },
        "scope_record": scopes.SCOPE_RECORD_NAME,
        "growth_table": scopes.GROWTH_DATA_NAME,
        "lineage_dir": splits.LINEAGE_DIR_NAME,
        "rules": [
            "never pool splits: each split is a medium switch, analysed alone",
            "never pool scopes: an interface scope is a partner-rich subset, "
            "not a distance result",
        ],
    }


def describe(parser: argparse.ArgumentParser) -> dict[str, Any]:
    from friendchip import __version__

    return {
        "schema": DESCRIBE_JSON_SCHEMA,
        "version": __version__,
        "stages": stages(),
        "commands": commands(parser),
        "config_keys": config_keys(),
        "parameter_help": {
            "keyed_by": "webapp control (data-param-help); not a config key",
            "joined_by": "data-config-key beside each data-param-help button",
            "entries": parameter_help(),
        },
        "layout": layout(),
    }
