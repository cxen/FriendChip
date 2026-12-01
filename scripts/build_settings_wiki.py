#!/usr/bin/env python3
"""Generate the wiki's Settings Reference from the webapp's own help text.

One page, ``Settings-Reference.md``: every webapp control that has a help popover, in
the order the webapp shows them (grouped by page and by Pipeline Settings panel),
each with why it is there, what it does, and the config keys it writes with their
defaults. Everything on it is read from the source the webapp itself serves:

* the help text: ``PARAM_HELP`` in ``webapp/static/js/param-help.js`` (``title``,
  ``body``, ``why``), read with ``friendchip describe``'s own grammar, imported from
  ``friendchip.cli.describe`` rather than copied, so the page and ``describe --json``
  cannot read one entry two ways;
* where a control sits: the ``data-param-help`` buttons of
  ``webapp/templates/index.html``, under their page and panel headings; which config
  keys it writes: ``describe``'s join of the same buttons' ``data-config-key``;
* each key's default: ``default_config()``.

So the page cannot drift from the app. Like the API reference
(``scripts/build_api_wiki.py``), it is generated at publish time and NEVER
committed: ``--out`` is required and may not lie inside the repository. Run it after
``api-docs`` when both write into the wiki clone, since ``api-docs --sidebar``
rewrites ``_Sidebar.md`` and this script adds its own link to the sidebar it finds.

    pixi run -e bioio python scripts/build_settings_wiki.py --out /tmp/settings-wiki
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
sys.path.insert(0, str(SRC))

from friendchip.cli.describe import (  # noqa: E402
    _ATTR_RE,
    _ENTRY_RE,
    _FIELD_RE,
    _TAG_RE,
    _js_concat,
    _plain,
    help_config_keys,
)

#: Help text with its tags dropped and entities decoded, whitespace collapsed: the
#: form ``friendchip describe`` gives an entry's ``title`` and ``text``.
plain = _plain

WEBAPP = SRC / "friendchip" / "webapp"
PARAM_HELP_JS = WEBAPP / "static" / "js" / "param-help.js"
INDEX_HTML = WEBAPP / "templates" / "index.html"

#: The page this script writes, and the wiki link title that reaches it.
PAGE_NAME = "Settings-Reference"
PAGE_TITLE = "Settings Reference"
#: The sidebar block this script appends to an existing ``_Sidebar.md`` in ``--out``.
SIDEBAR_BLOCK = f"\n**Settings**\n- [[{PAGE_TITLE}]]\n"

# What places a control in index.html: a page heading, a Pipeline Settings panel,
# and the help button itself (its attributes read in either order).
_LAYOUT_RE = re.compile(
    r'<h2 class="section-title">(?P<page>[^<]+)'
    r'|<span class="stage-acc-title">(?P<panel>[^<]+)</span>'
    r"|(?P<button><button\b[^>]*\bdata-param-help=[^>]*>)"
)
_CODE_RE = re.compile(r"<code>(.*?)</code>", re.S)


@dataclass(frozen=True)
class Control:
    """One help entry, placed where the webapp shows it."""

    key: str
    title: str
    body: str  # trusted HTML, as the popover shows it
    why: str  # plain text
    page: str
    panel: str
    config_keys: tuple[str, ...]


def read_help(js_path: Path = PARAM_HELP_JS) -> dict[str, dict[str, str]]:
    """``{help key: {field: text}}`` of every ``PARAM_HELP`` entry, in source order.

    The fields as written (``body`` keeps its HTML, which `body_markdown` reads),
    found by ``friendchip describe``'s grammar, which reads ``title``, ``body`` and
    ``why``.

    Args:
        js_path: The ``param-help.js`` to read.
    """
    source = js_path.read_text(encoding="utf-8")
    out: dict[str, dict[str, str]] = {}
    for head in _ENTRY_RE.finditer(source):
        fields: dict[str, str] = {}
        pos = head.end()
        while (field := _FIELD_RE.match(source, pos)) is not None:
            fields[field.group(1)] = _js_concat(field.group(2))
            pos = field.end()
        out[head.group(1)] = fields
    return out


def read_layout(
    html_path: Path = INDEX_HTML,
) -> list[tuple[str, str, str, tuple[str, ...]]]:
    """``(help key, page, panel, config keys)`` per help button, in page order.

    A key on several buttons is placed at its first. Its config keys are
    ``friendchip describe``'s join (`help_config_keys`): the union over its buttons.

    Args:
        html_path: The webapp page to read.
    """
    page = panel = ""
    order: list[str] = []
    placed: dict[str, tuple[str, str]] = {}
    for m in _LAYOUT_RE.finditer(html_path.read_text(encoding="utf-8")):
        if m.group("page"):
            page, panel = html.unescape(m.group("page")).strip(), ""
            continue
        if m.group("panel"):
            panel = html.unescape(m.group("panel")).strip()
            continue
        key = dict(_ATTR_RE.findall(m.group("button")))["data-param-help"]
        if key not in placed:
            order.append(key)
            placed[key] = (page, panel)
    joins = help_config_keys(html_path)
    return [(k, *placed[k], tuple(joins.get(k, []))) for k in order]


def controls(
    js_path: Path = PARAM_HELP_JS, html_path: Path = INDEX_HTML
) -> list[Control]:
    """Every help entry joined to its place in the webapp, in page order.

    An entry with no button on the page is listed last, under "Other controls".

    Args:
        js_path: The ``param-help.js`` to read.
        html_path: The webapp page that places each entry.
    """
    help_ = read_help(js_path)
    out: list[Control] = []
    seen: set[str] = set()
    for key, page, panel, config_keys in read_layout(html_path):
        if key not in help_:
            continue
        seen.add(key)
        out.append(_control(key, help_[key], page, panel, config_keys))
    for key, fields in help_.items():
        if key not in seen:
            out.append(_control(key, fields, "Other controls", "", ()))
    return out


def _control(
    key: str, fields: dict[str, str], page: str, panel: str, config_keys: tuple[str, ...]
) -> Control:
    return Control(
        key=key,
        title=fields.get("title", key),
        body=fields.get("body", ""),
        why=fields.get("why", ""),
        page=page or "Other controls",
        panel=panel,
        config_keys=config_keys,
    )


def body_markdown(body: str) -> str:
    """A help body's HTML as Markdown: code spans, bold and italics kept.

    A ``<code>`` span becomes a backticked span with its entities decoded
    (``&lt;prefix&gt;`` reads as ``<prefix>``); ``<sub>``/``<sup>`` stay as HTML,
    which the wiki renders; every other tag is dropped. Entities outside code stay
    as written, so a ``&lt;`` is never read as markup.

    Args:
        body: The ``body`` field of a ``PARAM_HELP`` entry.
    """
    spans: list[str] = []

    def stash(m: re.Match[str]) -> str:
        inner = html.unescape(_TAG_RE.sub("", m.group(1)))
        tick = "``" if "`" in inner else "`"
        spans.append(f"{tick}{inner}{tick}")
        return f"\x00{len(spans) - 1}\x00"

    text = _CODE_RE.sub(stash, body)
    text = re.sub(r"</?(?:strong|b)>", "**", text)
    text = re.sub(r"</?(?:em|i)>", "*", text)
    text = re.sub(r"<(?!/?su[bp]>)[^>]+>", "", text)
    text = " ".join(text.split())
    return re.sub(r"\x00(\d+)\x00", lambda m: spans[int(m.group(1))], text)


def _config_value(config: dict[str, Any], key: str) -> tuple[bool, Any]:
    node: Any = config
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return False, None
        node = node[part]
    return True, node


def _default_text(found: bool, value: Any) -> str:
    if not found:
        return "not in the default config"
    if value is None or value == "" or value == [] or value == {}:
        return "blank"
    text = json.dumps(value, ensure_ascii=False)
    return f"``{text}``" if "`" in text else f"`{text}`"


def _headings(items: list[Control]) -> list[str]:
    """One heading per control, unique on the page: a title two controls share
    takes its panel (or page), and the help key if that is still not enough."""
    titles = [c.title for c in items]
    heads = [
        f"{c.title} ({c.panel or c.page})" if titles.count(c.title) > 1 else c.title
        for c in items
    ]
    return [
        f"{h} ({c.key})" if heads.count(h) > 1 else h
        for h, c in zip(heads, items, strict=True)
    ]


def build_page(
    items: list[Control] | None = None, config: dict[str, Any] | None = None
) -> str:
    """The Settings Reference page as Markdown.

    Args:
        items: The controls to list; defaults to `controls()` on the packaged files.
        config: The defaults to show; defaults to ``default_config()``.
    """
    if items is None:
        items = controls()
    if config is None:
        from friendchip.config.store import default_config

        config = default_config()
    lines = [
        f"# {PAGE_TITLE}",
        "",
        "Every setting the webapp shows with a help button, in the order the webapp "
        "shows them: why it is there, what it does, and the config keys it writes "
        "with their defaults. The text is the webapp's own help, so this page and "
        "the popovers say the same thing. For a tour of the webapp and how a config "
        "is saved, see [[Configuration and the Webapp]].",
        "",
        "This page is generated from the source each time the wiki is published; "
        "do not edit it by hand.",
    ]
    page = panel = None
    for control, heading in zip(items, _headings(items), strict=True):
        if control.page != page:
            page, panel = control.page, None
            lines += ["", f"## {page}"]
        if control.panel and control.panel != panel:
            panel = control.panel
            lines += ["", f"### {panel}"]
        level = "####" if control.panel else "###"
        lines += ["", f"{level} {heading}", ""]
        if control.why:
            lines += [f"**Why it is here.** {control.why}", ""]
        lines += [f"**What it does.** {body_markdown(control.body)}", ""]
        if control.config_keys:
            lines += ["| Config key | Default |", "|---|---|"]
            for key in control.config_keys:
                found, value = _config_value(config, key)
                lines.append(f"| `{key}` | {_default_text(found, value)} |")
        else:
            lines.append("This control writes no config key.")
    return "\n".join(lines) + "\n"


def _refuse_out_dir(out: Path) -> None:
    resolved = out.resolve()
    if resolved == REPO or REPO in resolved.parents:
        raise SystemExit(
            f"--out {out} is inside the repository. The Settings Reference is "
            "generated at publish time and never committed; write it to the wiki "
            "clone or a temp dir."
        )


def write_page(text: str, out: Path) -> list[Path]:
    """Write the page into ``out``, and link it from ``out/_Sidebar.md`` if there is one.

    Args:
        text: The page, from `build_page()`.
        out: The directory to write into; refused when inside the repository.
    """
    _refuse_out_dir(out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{PAGE_NAME}.md"
    path.write_text(text, encoding="utf-8")
    written = [path]
    sidebar = out / "_Sidebar.md"
    if sidebar.is_file():
        current = sidebar.read_text(encoding="utf-8")
        if f"[[{PAGE_TITLE}]]" not in current:
            sidebar.write_text(current.rstrip("\n") + "\n" + SIDEBAR_BLOCK,
                               encoding="utf-8")
            written.append(sidebar)
    return written


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="directory to write the page into (never inside the repo)",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    written = write_page(build_page(), args.out)
    print(f"wrote {', '.join(p.name for p in written)} to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
