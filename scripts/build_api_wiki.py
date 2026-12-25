#!/usr/bin/env python3
"""Generate the wiki's API reference from the source, without importing it.

Two sections (user 2026-11-14):

* **API** -- the public names of every area: functions, classes (with their public
  methods and fields) and UPPER_CASE module constants. A module with ``__all__``
  documents exactly the names it both lists and defines. Modules whose file name
  starts with ``_``, the marimo templates and ``__main__`` are left out.
* **Developer reference** -- the import surface of ``friendchip.runners._helpers``
  (its ``_SUBMODULE_FOR`` table), underscore names included, one page per
  submodule. ``API-Runner-Helpers`` indexes its public names and links there.
  The underscore functions inside individual runners are left out: they are one
  stage's implementation detail.

The pages are generated at publish time and NEVER committed (a committed copy goes
stale with every docstring edit). ``--out`` is required and may not lie inside the
repository. It reads ``src/`` with griffe, statically (``allow_inspection=False``),
so modules that import only in the ``omnipose`` or ``tracking`` env are covered from
``bioio``, with no GPU library loaded; griffe resolves re-exports and ``__all__``,
and this script adds the ``#:`` comment form of an attribute docstring. Runs in the
``bioio`` env, where griffe is declared. Pass the committed ``wiki/_Sidebar.md`` with ``--sidebar`` to
write a sidebar with the API block appended.

    pixi run -e bioio api-docs --out /tmp/api-wiki
    pixi run -e bioio api-docs --out ../FriendChip.wiki --sidebar wiki/_Sidebar.md
"""

from __future__ import annotations

import argparse
import ast
import builtins
import importlib
import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

import griffe

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
PACKAGE = "friendchip"
HELPERS = f"{PACKAGE}.runners._helpers"

#: (page name, title, module-path prefixes it collects). Every module lands on the
#: first page whose prefix matches; the empty prefix catches the top-level modules.
API_PAGES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("API-Config", "Config", ("config",)),
    ("API-IO", "IO", ("io",)),
    ("API-Image", "Image", ("image",)),
    ("API-Stages", "Stages", ("stages",)),
    ("API-Runners", "Runners", ("runners",)),
    ("API-CLI", "CLI", ("cli",)),
    ("API-Webapp", "Webapp", ("webapp",)),
    ("API-Notify", "Notify", ("notify",)),
    ("API-UI", "UI", ("ui",)),
    ("API-Package", "Top-level modules", ("",)),
)
HELPERS_INDEX_PAGE = "API-Runner-Helpers"
LANDING_PAGE = "API"
DEV_PAGE_PREFIX = "Dev-Helpers-"

#: Constant values longer than this are shown elided.
_MAX_VALUE_CHARS = 70
#: Signatures longer than this are written one parameter per line.
_MAX_SIGNATURE_CHARS = 88


# --------------------------------------------------------------------------------
# Anchors: ONE slug rule, shared with the generated pages' link check.
# --------------------------------------------------------------------------------


def github_slug(heading: str) -> str:
    """The anchor GitHub gives a heading: lower case, punctuation dropped, spaces
    to hyphens. Code-span backticks are punctuation, so they vanish too."""
    text = heading.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def page_file_name(link_target: str) -> str:
    """The wiki file a ``[[Target]]`` link names (spaces read as hyphens)."""
    return link_target.strip().replace(" ", "-")


# --------------------------------------------------------------------------------
# Reading the source
# --------------------------------------------------------------------------------


@dataclass
class Entry:
    """One documented name."""

    name: str
    kind: str  # "function" | "class" | "constant" | "method"
    signature: str
    docstring: str | None
    module: str  # the dotted module that DEFINES it
    members: list[Entry] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    defined_as: str = ""  # the name at its definition, when imported under an alias

    @property
    def public(self) -> bool:
        return not self.name.startswith("_")


@dataclass
class Module:
    """One source module and what it defines."""

    name: str  # dotted, e.g. friendchip.runners.growth_analysis
    path: Path
    docstring: str | None
    entries: dict[str, Entry]
    exported: list[str] | None  # __all__ when griffe could read it

    @property
    def relative(self) -> str:
        """The dotted path below the package (``runners.growth_analysis``)."""
        return self.name.removeprefix(PACKAGE).lstrip(".")


def load_package(src: Path = SRC) -> griffe.Module:
    """The package as griffe reads it: statically, never importing a module.

    griffe skips an implicit namespace package (a directory with no ``__init__.py``;
    ``friendchip.stages`` is one), so those files are visited here and attached by
    hand. ``unread_source_files`` is the guard that nothing else is missed.
    """
    loader = griffe.GriffeLoader(search_paths=[str(src)], allow_inspection=False)
    package = loader.load(PACKAGE)
    assert isinstance(package, griffe.Module)
    for directory in _namespace_dirs(src):
        parent = package
        rel = directory.relative_to(src / PACKAGE).parts
        for depth, part in enumerate(rel):
            if part not in parent.members:
                path = src / PACKAGE / Path(*rel[: depth + 1])
                parent.set_member(
                    part, griffe.Module(part, filepath=path, parent=parent)
                )
            child = parent.members[part]
            if not isinstance(child, griffe.Module):
                raise SystemExit(
                    f"{child.path}: expected a package, found {child.kind}"
                )
            parent = child
        for file in sorted(directory.glob("*.py")):
            code = file.read_text(encoding="utf-8")
            loader.lines_collection[file] = code.splitlines()
            module = griffe.visit(
                file.stem,
                filepath=file,
                code=code,
                parent=parent,
                extensions=loader.extensions,
                lines_collection=loader.lines_collection,
                modules_collection=loader.modules_collection,
            )
            parent.set_member(file.stem, module)
    loader.resolve_aliases(external=False)
    # Package-level extension hooks ran inside loader.load(), before the namespace
    # modules were attached; run them again so (e.g.) a `stages` dataclass also
    # gets its synthesised constructor. The dataclasses hook skips a class that
    # already has an `__init__`, so a second pass changes nothing it already did.
    loader.extensions.call("on_package", pkg=package, loader=loader)
    return package


def _namespace_dirs(src: Path) -> list[Path]:
    """Source directories holding modules but no ``__init__.py``."""
    root = src / PACKAGE
    return sorted(
        d
        for d in root.rglob("*")
        if d.is_dir()
        and "__pycache__" not in d.parts
        and "notebooks" not in d.relative_to(root).parts
        and not (d / "__init__.py").exists()
        and any(d.glob("*.py"))
    )


def unread_source_files(src: Path = SRC) -> list[str]:
    """Module files under ``src/`` that never reached griffe's model -- a package
    shape griffe skips would otherwise drop out of the reference silently."""
    read = {
        Path(m.filepath).resolve()
        for m in iter_griffe_modules(load_package(src))
        if not isinstance(m.filepath, list)
    }
    root = src / PACKAGE
    return sorted(
        str(path.relative_to(src))
        for path in root.rglob("*.py")
        if "notebooks" not in path.relative_to(root).parts
        and "__pycache__" not in path.parts
        and path.resolve() not in read
    )


def iter_griffe_modules(package: griffe.Module) -> Iterator[griffe.Module]:
    """Every module of the package, the marimo templates excluded."""
    found: list[griffe.Module] = []
    stack = [package]
    while stack:
        module = stack.pop()
        if "notebooks" in module.path.split("."):
            continue
        found.append(module)
        stack.extend(
            m
            for m in module.modules.values()
            if not m.is_alias and isinstance(m, griffe.Module)
        )
    yield from sorted(found, key=lambda m: m.path)


#: One issue-tracker reference: the project prefix, a short id and any dotted
#: child numbers, optionally code-quoted, with a leading role word ("decision
#: <id>", "bd show <id>") and a trailing item tag ("<id> #9", "<id> B3").
_TRACKER_REF = (
    r"(?:(?:bead|decision|epic|see|bd show)\s+)?`{0,2}fc-[a-z0-9]{2,4}(?:\.\d+)*`{0,2}"
    r"(?:\s+(?:#\d+|[A-Z]\d{1,2}))?"
)
#: A parenthesised aside, possibly wrapped across lines, with no nested parens.
_ASIDE = re.compile(r"[ \t]*\(([^()]*)\)")
_ASIDE_ITEM = re.compile(
    rf"\s*(?:{_TRACKER_REF}|user,?\s+\d{{4}}-\d{{2}}-\d{{2}}|\d{{4}}-\d{{2}}-\d{{2}})\s*",
    re.IGNORECASE,
)
_TRACKER_ANYWHERE = re.compile(r"\bfc-[a-z0-9]{2,4}(?:\.\d+)*\b")


_USER_DATE = re.compile(r"\buser,\s+(?=\d{4}-\d{2}-\d{2})", re.IGNORECASE)


def _drop_tracker_asides(match: re.Match[str]) -> str:
    """One ``( … )`` aside with its tracker items removed, or nothing at all when
    every item was one (with the space before it, so no ``word .`` is left).
    The kept items keep the separator that followed each of them."""
    body = _USER_DATE.sub("user ", match.group(1))  # "user, 2026-…" is ONE item
    parts = re.split(r"([;,])", body)
    items, seps = parts[::2], [*parts[1::2], ""]
    kept = [
        (item.strip(), sep)
        for item, sep in zip(items, seps, strict=True)
        if item.strip() and not _ASIDE_ITEM.fullmatch(item)
    ]
    if not kept:
        return ""
    if len(kept) == len(items):
        return match.group(0)
    lead = match.group(0)[: len(match.group(0)) - len(match.group(0).lstrip())]
    text = "".join(f"{item}{sep} " for item, sep in kept[:-1]) + kept[-1][0]
    return f"{lead}({text})"


def public_prose(doc: str | None) -> str | None:
    """A docstring as the PUBLISHED wiki shows it: issue-tracker references and
    dated attributions removed.

    The source keeps them, because a developer follows them to the measurement
    behind a rule; a reader of the public wiki cannot open the tracker. Only a
    reference in a parenthesised aside is removable without breaking the
    sentence, so that is the house style for one in a docstring
    (``ThePublishedApiWikiIsWrittenForAnyUserTests`` fails on any other).
    """
    if not doc:
        return doc
    return _ASIDE.sub(_drop_tracker_asides, doc)


def _docstring(obj: griffe.Object) -> str | None:
    return public_prose(obj.docstring.value) if obj.docstring else None


def _comment_doc(obj: griffe.Object) -> str | None:
    """``#:`` comments right above a definition: the Sphinx attribute-doc form, which
    58 of this package's modules use and griffe does not read."""
    lines = obj.module.lines if obj.lineno else None
    if not lines or not obj.lineno:
        return None
    comment: list[str] = []
    index = obj.lineno - 2  # 0-based line above the statement
    while index >= 0 and lines[index].strip().startswith("#:"):
        comment.insert(0, lines[index].strip()[2:].strip())
        index -= 1
    return public_prose(" ".join(comment)) or None


def _expr(value: object) -> str:
    return str(value)


def _render_params(function: griffe.Function, *, drop_first: bool) -> list[str]:
    """Each parameter as PEP 8 writes it (``x: int = 1``, ``y=2``, ``*``, ``/``)."""
    params = list(function.parameters)
    if (
        drop_first
        and params
        and params[0].kind.value
        in (
            "positional-only",
            "positional or keyword",
        )
    ):
        params = params[1:]
    out: list[str] = []
    seen_star = False
    for index, param in enumerate(params):
        kind = param.kind.value
        if kind == "variadic positional":
            seen_star = True
            text = f"*{param.name}"
        elif kind == "variadic keyword":
            text = f"**{param.name}"
        else:
            if kind == "keyword-only" and not seen_star:
                out.append("*")
                seen_star = True
            text = param.name
        if param.annotation is not None:
            text += f": {_expr(param.annotation)}"
        if param.default is not None and not kind.startswith("variadic"):
            sep = " = " if param.annotation is not None else "="
            text += sep + _expr(param.default)
        out.append(text)
        nxt = params[index + 1].kind.value if index + 1 < len(params) else None
        if kind == "positional-only" and nxt != "positional-only":
            out.append("/")
    return out


def _decorator_lines(obj: griffe.Function | griffe.Class) -> str:
    return "".join(f"@{_expr(d.value)}\n" for d in obj.decorators)


def _signature(
    function: griffe.Function, *, drop_first: bool, name: str | None = None
) -> str:
    pieces = _render_params(function, drop_first=drop_first)
    ret = f" -> {_expr(function.returns)}" if function.returns is not None else ""
    prefix = "async def" if "async" in function.labels else "def"
    label = name or function.name
    one_line = f"{prefix} {label}({', '.join(pieces)}){ret}"
    if len(one_line) <= _MAX_SIGNATURE_CHARS:
        return one_line
    body = "".join(f"    {p},\n" for p in pieces)
    return f"{prefix} {label}(\n{body}){ret}"


def _constant_signature(attribute: griffe.Attribute) -> str:
    text = attribute.name
    if attribute.annotation is not None:
        text += f": {_expr(attribute.annotation)}"
    if attribute.value is not None:
        value = _expr(attribute.value)
        if "\n" in value or len(value) > _MAX_VALUE_CHARS:
            value = "..."
        text += f" = {value}"
    return text


def _is_property(attribute: griffe.Attribute) -> bool:
    return "property" in attribute.labels


def _in_class_body(attribute: griffe.Attribute, cls: griffe.Class) -> bool:
    """True when the attribute is declared in the class body, not inside a method."""
    line = attribute.lineno or 0
    for member in cls.members.values():
        if member.is_alias or not isinstance(member, griffe.Function):
            continue
        if (
            member.lineno
            and member.endlineno
            and member.lineno <= line <= member.endlineno
        ):
            return False
    return True


def _method_entry(function: griffe.Function, module: str) -> Entry:
    labels = {_expr(d.value) for d in function.decorators}
    drop_first = "staticmethod" not in labels
    sig = _decorator_lines(function) + _signature(function, drop_first=drop_first)
    return Entry(function.name, "method", sig, _docstring(function), module)


def _class_entry(cls: griffe.Class, module: str) -> Entry:
    bases = [_expr(b) for b in cls.bases] + [
        f"{k}={_expr(v)}" for k, v in (cls.keywords or {}).items()
    ]
    signature = _decorator_lines(cls) + f"class {cls.name}"
    if bases:
        signature += f"({', '.join(bases)})"
    entry = Entry(cls.name, "class", signature, _docstring(cls), module)
    for name, member in cls.members.items():
        if member.is_alias:
            continue
        if name == "__init__" and isinstance(member, griffe.Function):
            init = _signature(member, drop_first=True, name="__init__")
            entry.signature += "\n" + init.replace(
                "def __init__", "    # constructor: __init__", 1
            )
            continue
        if name.startswith("_"):
            continue
        if isinstance(member, griffe.Function):
            entry.members.append(_method_entry(member, module))
        elif isinstance(member, griffe.Attribute):
            if _is_property(member):
                decorator = (
                    "cached_property" if "cached" in member.labels else "property"
                )
                sig = f"@{decorator}\n{member.name}"
                if member.annotation is not None:
                    sig += f": {_expr(member.annotation)}"
                entry.members.append(
                    Entry(member.name, "method", sig, _docstring(member), module)
                )
                continue
            if member.annotation is None or "ClassVar" in _expr(member.annotation):
                continue
            if not _in_class_body(member, cls):
                continue  # `self.x: T = ...` inside a method is state, not a field
            text = f"{member.name}: {_expr(member.annotation)}"
            if member.value is not None:
                value = _expr(member.value)
                text += f" = {value if len(value) <= _MAX_VALUE_CHARS else '...'}"
            doc = _docstring(member) or _comment_doc(member)
            entry.fields.append(f"{text}  # {doc}" if doc else text)
    return entry


def entry_for(obj: griffe.Object, name: str | None = None) -> Entry | None:
    """One griffe object as an Entry, under ``name`` when it is imported by an alias."""
    entry = _entry_for(obj, name)
    if entry is not None:
        entry.defined_as = obj.name
    return entry


def _entry_for(obj: griffe.Object, name: str | None) -> Entry | None:
    module = obj.module.path
    if isinstance(obj, griffe.Function):
        sig = _decorator_lines(obj) + _signature(obj, drop_first=False, name=name)
        return Entry(name or obj.name, "function", sig, _docstring(obj), module)
    if isinstance(obj, griffe.Class):
        entry = _class_entry(obj, module)
        if name and name != obj.name:
            entry = replace(entry, name=name)
        return entry
    if isinstance(obj, griffe.Attribute):
        doc = _docstring(obj) or _comment_doc(obj)
        sig = _constant_signature(obj)
        if name and name != obj.name:
            sig = name + sig[len(obj.name) :]
        return Entry(name or obj.name, "constant", sig, doc, module)
    return None


def _exports(module: griffe.Module) -> list[str] | None:
    exports = module.exports
    if exports is None:
        return None
    return [e if isinstance(e, str) else e.name for e in exports]


def module_from_griffe(module: griffe.Module) -> Module:
    """The definitions of one module (its imports are documented where defined)."""
    entries: dict[str, Entry] = {}
    for name, member in module.members.items():
        if (
            isinstance(member, griffe.Alias)
            or name.startswith("__")
            or isinstance(member, griffe.Module)
        ):
            continue
        entry = entry_for(member)
        if entry is not None:
            entries[name] = entry
    filepath = module.filepath
    return Module(
        module.path,
        filepath[0] if isinstance(filepath, list) else filepath,
        _docstring(module),
        entries,
        _exports(module),
    )


def read_package(src: Path = SRC) -> list[Module]:
    return [module_from_griffe(m) for m in iter_griffe_modules(load_package(src))]


def is_private_module(module: Module) -> bool:
    """A module whose own file name (or package) says it is internal."""
    parts = module.name.split(".")
    leaf = module.path.stem
    if leaf == "__main__":
        return True
    if leaf.startswith("_") and leaf != "__init__":
        return True
    # A package named _x (runners._helpers) is internal as a whole; its import
    # surface is documented by the Developer reference instead.
    return any(p.startswith("_") for p in parts[1:])


def api_entries(module: Module) -> list[Entry]:
    """The names the API section documents for one module."""
    out: list[Entry] = []
    for name, entry in module.entries.items():
        if module.exported is not None:
            if name not in module.exported:
                continue
        elif not entry.public:
            continue
        # Only UPPER_CASE constants are API; `logger = getLogger(...)` is not
        # (unless `__all__` lists it).
        if (
            entry.kind == "constant"
            and module.exported is None
            and not re.fullmatch(r"[A-Z][A-Z0-9_]*", name)
        ):
            continue
        out.append(entry)
    return out


def helpers_surface(
    src: Path = SRC, package: griffe.Module | None = None
) -> dict[str, str]:
    """``_helpers``' import surface: name -> submodule, from ``_SUBMODULE_FOR``."""
    package = package or load_package(src)
    table = package["runners._helpers"].members.get("_SUBMODULE_FOR")
    if not isinstance(table, griffe.Attribute) or table.value is None:
        raise SystemExit(f"{HELPERS}: no _SUBMODULE_FOR table")
    try:
        surface = ast.literal_eval(_expr(table.value))
    except (ValueError, SyntaxError) as exc:
        raise SystemExit(f"{HELPERS}: _SUBMODULE_FOR is not a literal dict") from exc
    return {str(k): str(v) for k, v in surface.items()}


def resolve_helpers(
    package: griffe.Module, surface: dict[str, str]
) -> dict[str, Entry]:
    """Each surface name -> the entry defining it, under the name it is imported by
    (``_now_utc`` is ``config.store.utc_now_iso`` re-exported under an alias)."""
    out: dict[str, Entry] = {}
    for name, target in helpers_targets(package, surface).items():
        entry = entry_for(target, name=name)
        if entry is None:
            raise SystemExit(
                f"{HELPERS}.{surface[name]}: `{name}` is not a function, class or "
                "constant"
            )
        out[name] = entry
    return out


def helpers_targets(
    package: griffe.Module, surface: dict[str, str]
) -> dict[str, griffe.Object]:
    """Each surface name -> the griffe object defining it, aliases followed."""
    out: dict[str, griffe.Object] = {}
    for name, stem in surface.items():
        submodule = package[f"runners._helpers.{stem}"]
        member = submodule.members.get(name)
        if member is None:
            raise SystemExit(
                f"{HELPERS}.{stem}: `{name}` is in _SUBMODULE_FOR but neither defined "
                "nor imported there"
            )
        try:
            target = member.final_target if member.is_alias else member
        except griffe.AliasResolutionError as exc:
            raise SystemExit(
                f"{HELPERS}.{stem}: cannot resolve `{name}`: {exc}"
            ) from exc
        assert isinstance(target, griffe.Object)
        out[name] = target
    return out


# --------------------------------------------------------------------------------
# Google-style ``Args:`` sections: the one place a docstring names parameters
# --------------------------------------------------------------------------------

#: A line that heads a parameters section, in any style a reader would recognise
#: (the colon optional, so a numpy ``Parameters`` header is caught too). griffe's
#: Google parser reads only ``Args:`` and its synonyms after a blank line; a header
#: it did not read is reported, so a section is never silently prose.
_PARAM_HEADER = re.compile(
    r"^[ \t]*(?:Args|Arguments|Parameters|Params)[ \t]*:?[ \t]*$", re.MULTILINE
)


def documented_parameters(docstring: str | griffe.Docstring | None) -> list[str] | None:
    """The names a docstring's Google-style ``Args:`` section documents, stars
    stripped (``*args`` -> ``args``), or ``None`` when it has no such section."""
    if not docstring:
        return None
    if isinstance(docstring, str):
        docstring = griffe.Docstring(docstring)
    names: list[str] | None = None
    for section in griffe.parse_google(docstring, warnings=False):
        if section.kind is griffe.DocstringSectionKind.parameters:
            names = (names or []) + [p.name.lstrip("*") for p in section.value]
    return names


def signature_parameters(function: griffe.Function) -> list[str]:
    """The parameters an ``Args:`` section documents: all of them, less a method's
    ``self`` / ``cls``."""
    names = [p.name for p in function.parameters]
    if (
        isinstance(function.parent, griffe.Class)
        and names
        and "staticmethod" not in function.labels
    ):
        names = names[1:]
    return names


def _iter_documented_callables(
    obj: griffe.Object,
) -> Iterator[tuple[griffe.Object, griffe.Function | None]]:
    """(object carrying the docstring, function whose signature it describes) for
    every function, method and class below ``obj``; a class's ``Args:`` describes
    its constructor, ``None`` when griffe sees no ``__init__`` on it."""
    for member in obj.members.values():
        if member.is_alias or isinstance(member, griffe.Module):
            continue
        if isinstance(member, griffe.Function):
            yield member, member
        elif isinstance(member, griffe.Class):
            init = member.members.get("__init__")
            own = isinstance(init, griffe.Function) and not init.is_alias
            yield member, init if own and isinstance(init, griffe.Function) else None
            yield from _iter_documented_callables(member)


#: Bases whose constructor takes the annotated class-body fields, in order.
_FIELD_CONSTRUCTOR_BASES = ("NamedTuple", "TypedDict")


def _field_parameters(cls: griffe.Class) -> list[str] | None:
    """A ``NamedTuple`` / ``TypedDict``'s constructor parameters: its annotated
    class-body fields. ``None`` for any other class."""
    bases = [_expr(b).rsplit(".", 1)[-1] for b in cls.bases]
    if not any(b in _FIELD_CONSTRUCTOR_BASES for b in bases):
        return None
    return [
        name
        for name, member in cls.members.items()
        if isinstance(member, griffe.Attribute)
        and not member.is_alias
        and member.annotation is not None
        and "ClassVar" not in _expr(member.annotation)
    ]


def args_section_problems(
    obj: griffe.Object, function: griffe.Function | None
) -> list[str]:
    """What is wrong with one docstring's ``Args:`` section, against ``function``.

    A documented name the signature does not have (renamed or removed), a parameter
    the section leaves out (added after it was written), and a parameters header
    griffe did not read as a section (no blank line above it, numpy style). A
    class with no ``__init__`` griffe can see is checked against its fields when it
    is a ``NamedTuple`` / ``TypedDict``, and is otherwise a problem itself: its
    section would be held to nothing.
    """
    raw = obj.docstring.value if obj.docstring else ""
    documented = documented_parameters(obj.docstring)
    where = f"{obj.path} ({_source_location(obj)})"
    if documented is None:
        if _PARAM_HEADER.search(raw):
            return [
                f"{where}: a parameters header griffe does not read as a Google "
                "`Args:` section (numpy style, or no blank line above it; write "
                "`Args:` and `name: text` entries indented under it)"
            ]
        return []
    if function is not None:
        signature = signature_parameters(function)
    else:
        fields = _field_parameters(obj) if isinstance(obj, griffe.Class) else None
        if fields is None:
            return [
                f"{where}: an `Args:` section on a class whose constructor griffe "
                "cannot see (inherited, or built at run time); document the "
                "parameters where the constructor is defined"
            ]
        signature = fields
    problems = [
        f"{where}: documents `{name}`, which the signature does not have"
        for name in documented
        if name not in signature
    ]
    problems += [
        f"{where}: its `Args:` section leaves out `{name}`"
        for name in signature
        if name not in documented
    ]
    return problems


def _source_location(obj: griffe.Object) -> str:
    filepath = obj.filepath
    path = Path(filepath[0] if isinstance(filepath, list) else filepath)
    try:
        shown = path.resolve().relative_to(REPO)
    except ValueError:
        shown = path
    return f"{shown}:{obj.lineno}"


def docstring_parameter_problems(src: Path = SRC) -> list[str]:
    """Every ``Args:`` section in the package that disagrees with its signature.

    Checked on every function, method and class griffe reads, underscore names
    included: a section that exists must be right, wherever it is.
    """
    problems: list[str] = []
    for module in iter_griffe_modules(load_package(src)):
        for obj, function in _iter_documented_callables(module):
            problems += args_section_problems(obj, function)
    return sorted(problems)


# --------------------------------------------------------------------------------
# Code names a docstring writes
#
# A docstring that names a function which is gone describes the old code. What marks
# a code name is how it is WRITTEN: as a call (`name()`), with a leading underscore
# (`_name`), or in a Sphinx role (:func:`name`). A bare `name` cannot be told from a
# column, a config key or a file, so it is not read. A name so written must be spelled
# by the code: an identifier of src/ or scripts/, a function or class of the test suite,
# a JavaScript or installer function, a library's own name, or (a column, an SQL or CSS
# function, a file-name piece) a word of a string that src/ code holds. Docstrings,
# comments and a test's strings never count: they are what goes stale.
# --------------------------------------------------------------------------------

_CODE_ROLES = "func|meth|class|data|attr|exc|const|mod|obj"
_DOC_SPAN = re.compile(rf"(:(?:{_CODE_ROLES}):)?(`+)(.+?)\2", re.S)
_DOTTED = r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*"
_CALL_SPAN = re.compile(rf"({_DOTTED})\(\)")
#: With arguments only a snake_case name is read: `f(x)` and `K0(d / r)` are formulas.
_ARGS_CALL_SPAN = re.compile(rf"({_DOTTED})\(.+\)", re.S)
_PRIVATE = re.compile(r"_[A-Za-z]\w*")
_JS_COMMENT = re.compile(r"/\*.*?\*/|(?<!:)//[^\n]*", re.S)
_WORD = re.compile(r"\w+")


@dataclass
class CodeNames:
    """What the code spells: its identifiers, and the words of its strings."""

    names: set[str] = field(default_factory=set)
    words: set[str] = field(default_factory=set)

    def spells(self, name: str) -> bool:
        """True for an identifier or a string's word; for ``_name`` also the tail of
        a longer word (a column or file name is put together from such pieces)."""
        if name in self.names or name in self.words:
            return True
        return bool(_PRIVATE.fullmatch(name)) and any(
            f"_{word}".endswith(name) for word in self.words
        )


def _python_files(root: Path) -> list[Path]:
    return [
        p
        for p in sorted(root.rglob("*.py"))
        if not {"__pycache__", "__marimo__"} & set(p.parts)
        and not p.name.startswith("._")
    ]


def _bare_strings(tree: ast.Module) -> list[ast.Constant]:
    """Every string that is a statement: docstrings, an attribute's included."""
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    ]


def _add_python_names(tree: ast.Module, code: CodeNames, *, strings: bool) -> None:
    docs = {id(node) for node in _bare_strings(tree)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            code.names.add(node.name)
        elif isinstance(node, ast.Name):
            code.names.add(node.id)
        elif isinstance(node, ast.Attribute):
            code.names.add(node.attr)
        elif isinstance(node, (ast.arg, ast.keyword)):
            code.names.add(node.arg or "")
        elif isinstance(node, ast.alias):
            code.names.update(f"{node.name}.{node.asname or ''}".split("."))
        elif (
            strings
            and isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docs
        ):
            code.words.update(_WORD.findall(node.value))


def read_code_names(root: Path = REPO) -> CodeNames:
    """Every name the tree at ``root`` defines or uses (see the section comment)."""
    code = CodeNames()
    for top in ("src", "scripts"):
        for path in _python_files(root / top):
            code.names.add(path.parent.name if path.stem == "__init__" else path.stem)
            tree = ast.parse(path.read_text(encoding="utf-8"))
            _add_python_names(tree, code, strings=top == "src")
    for path in _python_files(root / "tests"):
        code.names.add(path.stem)
        text = path.read_text(encoding="utf-8")
        # At a line's start in class or module scope: a fixture's toy source, inside a
        # string, is mostly deeper, and a name it adds can only hide a finding.
        code.names.update(re.findall(r"^(?: {4})?(?:def|class) (\w+)", text, re.M))
    for path in (root / "src").rglob("*.js"):
        if "vendor" not in path.parts:
            text = path.read_text(encoding="utf-8")
            code.names.update(_WORD.findall(_JS_COMMENT.sub("", text)))
    for path in root.glob("*.sh"):
        text = path.read_text(encoding="utf-8")
        code.names.update(re.findall(r"^(\w+)\(\) *\{", text, re.M))
    return code


def written_code_names(doc: str) -> list[tuple[int, str, list[str]]]:
    """``(offset, span, names)`` for every code name ``doc`` writes as one: the last
    part of a call or a role's target, and every underscore part of a dotted name."""
    out: list[tuple[int, str, list[str]]] = []
    for match in _DOC_SPAN.finditer(doc):
        text = match.group(3).strip()
        if text.endswith(".py"):
            continue  # a file, perhaps a library's
        dotted = text.lstrip("~").removesuffix("()")
        names: list[str] = []
        if match.group(1) or _CALL_SPAN.fullmatch(text):
            names = [dotted.split(".")[-1]]
        elif call := _ARGS_CALL_SPAN.fullmatch(text):
            dotted = call.group(1)
            last = dotted.split(".")[-1]
            names = [last] if "_" in last else []
        if re.fullmatch(_DOTTED, dotted):
            parts = dotted.split(".")
            names += [p for p in parts if _PRIVATE.fullmatch(p) and p not in names]
        if names:
            out.append((match.start(3), text, names))
    return out


def _imported_modules(tree: ast.Module) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out.add(node.module)
    return out


def _library_defines(name: str, span: str, imported: set[str]) -> bool:
    """Whether a builtin, a standard-library module the file imports, or the library
    module the span itself spells (``scipy.stats.norm()``) has ``name``."""
    if hasattr(builtins, name):
        return True
    modules = {m for m in imported if m.split(".")[0] in sys.stdlib_module_names}
    prefix = span.lstrip("~").split("(")[0].rpartition(".")[0]
    if prefix and prefix.split(".")[0] in {m.split(".")[0] for m in imported}:
        modules.add(prefix)
    for module in sorted(modules):
        if module.split(".")[0] == PACKAGE:
            continue
        try:
            if hasattr(importlib.import_module(module), name):
                return True
        except ImportError:
            continue
    return False


def dead_docstring_names(root: Path = REPO) -> list[str]:
    """Every code name a docstring (or a ``#:`` comment) under ``src/`` writes that the
    code no longer spells, as ``path:line: `span```."""
    code = read_code_names(root)
    found: list[str] = []
    for path in _python_files(root / "src"):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        docs = [(node.lineno, str(node.value)) for node in _bare_strings(tree)]
        docs += [
            (n, line.strip())
            for n, line in enumerate(source.splitlines(), 1)
            if line.strip().startswith("#:")
        ]
        for first_line, doc in docs:
            for offset, span, names in written_code_names(doc):
                if all(
                    code.spells(n)
                    or _library_defines(n, span, _imported_modules(tree))
                    for n in names
                ):
                    continue
                line = first_line + doc.count("\n", 0, offset)
                found.append(f"{path.relative_to(root).as_posix()}:{line}: `{span}`")
    return sorted(found)


# --------------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------------

_CODE_SPAN = re.compile(r"(`+)(.+?)\1")


def _escape_prose_line(line: str) -> str:
    """Make a docstring line safe for GitHub markdown, code spans untouched.

    ``<scope>`` would be eaten as an HTML tag, ``[[x]]`` would become a wiki link
    and a leading ``#`` a heading.
    """
    out, pos = [], 0
    for m in _CODE_SPAN.finditer(line):
        out.append(_escape_plain(line[pos : m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(_escape_plain(line[pos:]))
    text = "".join(out)
    stripped = text.lstrip()
    if stripped.startswith("#"):
        text = text[: len(text) - len(stripped)] + "\\" + stripped
    return text


def _escape_plain(text: str) -> str:
    return text.replace("<", "&lt;").replace("[[", "\\[\\[")


#: A Google section at the docstring's own indentation: the header line and the
#: indented (or blank) lines under it.
_SECTION_BLOCK = re.compile(
    r"^(Args|Arguments|Parameters|Params|Returns|Yields|Raises):[ \t]*\n"
    r"(?:(?:[ \t]+\S.*|[ \t]*)(?:\n|$))+",
    re.MULTILINE,
)
_LIST_SECTIONS = {
    "Raises": griffe.DocstringSectionKind.raises,
    **dict.fromkeys(
        ("Args", "Arguments", "Parameters", "Params"),
        griffe.DocstringSectionKind.parameters,
    ),
}


def _render_section_block(match: re.Match[str]) -> str:
    """One Google section as markdown: ``Args:`` / ``Raises:`` as a list, ``Returns:``
    / ``Yields:`` as a paragraph. Markdown would otherwise run the indented lines
    into the paragraph above and leave them unescaped."""
    title, block = match.group(1), match.group(0)
    kind = _LIST_SECTIONS.get(title)
    shown = "Args" if kind is griffe.DocstringSectionKind.parameters else title
    items = []
    if kind is not None:
        # The parser reads a docstring's first line as its summary, never a section.
        parsed = griffe.parse_google(griffe.Docstring(f"-\n\n{block}"), warnings=False)
        for item in (i for s in parsed if s.kind is kind for i in s.value):
            text = " ".join(line.strip() for line in item.description.splitlines())
            if kind is griffe.DocstringSectionKind.raises:
                items.append(f"- `{_expr(item.annotation)}`: {text}")
            else:
                note = f" ({_expr(item.annotation)})" if item.annotation else ""
                items.append(f"- `{item.name}`{note}: {text}")
    if items:  # escaped with the rest of the prose
        return f"**{shown}:**\n\n" + "\n".join(items) + "\n\n"
    body = " ".join(line.strip() for line in block.splitlines()[1:] if line.strip())
    return f"**{shown}:** {body}\n\n"


def render_docstring(doc: str | None) -> str:
    if not doc:
        return "*No docstring.*\n"
    lines, in_fence = [], False
    doc = _SECTION_BLOCK.sub(_render_section_block, doc)
    for line in doc.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            lines.append(line)
            continue
        indented = line.startswith("    ")
        lines.append(line if in_fence or indented else _escape_prose_line(line))
    return "\n".join(lines).rstrip() + "\n"


def first_paragraph(doc: str | None) -> str:
    if not doc:
        return ""
    return doc.strip().split("\n\n", 1)[0].replace("\n", " ")


def summary_line(doc: str | None) -> str:
    text = first_paragraph(doc)
    sentence = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return _escape_prose_line(sentence).replace("|", "\\|")


def entry_heading(
    module: Module | str, entry: Entry, *, parent: Entry | None = None
) -> str:
    """The heading text of an entry -- module-qualified, so ``run`` never collides."""
    rel = module.relative if isinstance(module, Module) else module
    dotted = ".".join(p for p in (rel, parent.name if parent else "", entry.name) if p)
    return f"`{dotted}`"


def _render_entry(
    module: Module, entry: Entry, level: int, parent: Entry | None = None
) -> str:
    hashes = "#" * level
    parts = [f"{hashes} {entry_heading(module, entry, parent=parent)}\n"]
    parts.append(f"```python\n{entry.signature}\n```\n")
    if entry.fields:
        parts.append("Fields:\n\n```python\n" + "\n".join(entry.fields) + "\n```\n")
    if entry.docstring or entry.kind != "constant":
        parts.append(render_docstring(entry.docstring))
    for member in entry.members:
        parts.append(_render_entry(module, member, level + 1, parent=entry))
    return "\n".join(parts)


def _header(title: str, version: str, commit: str | None) -> str:
    source = f"v{version}" + (f", commit `{commit}`" if commit else "")
    return (
        f"# {title}\n\n"
        f"*Generated from the source ({source}) by `scripts/build_api_wiki.py`. "
        "Do not edit this page: edit the docstring and republish.*\n"
    )


def render_api_page(
    title: str, modules: list[Module], version: str, commit: str | None
) -> str:
    parts = [_header(f"API: {title}", version, commit)]
    toc = [f"- [`{m.name}`](#{github_slug(f'`{m.name}`')})" for m in modules]
    parts.append("\n".join(toc) + "\n")
    for module in modules:
        parts.append(f"## `{module.name}`\n")
        intro = first_paragraph(module.docstring)
        if intro:
            parts.append(_escape_prose_line(intro) + "\n")
        for entry in api_entries(module):
            parts.append(_render_entry(module, entry, 3))
    return "\n".join(parts)


def render_dev_page(
    submodule: Module,
    names: list[str],
    version: str,
    commit: str | None,
    resolved: dict[str, Entry],
) -> str:
    parts = [
        _header(
            f"Developer reference: `_helpers.{submodule.path.stem}`", version, commit
        ),
        "Import every name below from the package, never the submodule: "
        f"`from {HELPERS} import X`. Underscore names are included: this page "
        "documents the shared helpers' whole import surface.\n",
    ]
    if submodule.docstring:
        parts.append(render_docstring(submodule.docstring))
    for name in names:
        entry = resolved[name]
        text = _render_entry(dev_module_alias(submodule), entry, 3)
        if entry.module != submodule.name or entry.defined_as != name:
            heading, rest = text.split("\n", 1)
            where = f"`{entry.module}`"
            if entry.defined_as != name:
                where += f" as `{entry.defined_as}`"
            text = f"{heading}\n\n*Defined in {where}.*\n{rest}"
        parts.append(text)
    return "\n".join(parts)


def dev_module_alias(submodule: Module) -> Module:
    """Headings on a Developer page read as the package import (`_helpers.X`)."""
    alias = Module(
        f"{PACKAGE}._helpers",
        submodule.path,
        submodule.docstring,
        submodule.entries,
        submodule.exported,
    )
    return alias


def dev_page_name(submodule_stem: str) -> str:
    return f"{DEV_PAGE_PREFIX}{submodule_stem}"


def render_helpers_index(
    surface: dict[str, str],
    submodules: dict[str, Module],
    resolved: dict[str, Entry],
    dev_pages: dict[str, str],
    version: str,
    commit: str | None,
) -> str:
    parts = [
        _header("API: Runner helpers", version, commit),
        f"The public names of `{HELPERS}`, by submodule. Each links to its full entry in "
        "the Developer reference, which also lists the underscore helpers.\n",
    ]
    for stem in sorted({s for s in surface.values()}):
        names = sorted(
            n for n, s in surface.items() if s == stem and not n.startswith("_")
        )
        if not names:
            continue
        sub = submodules[stem]
        page = dev_page_name(stem)
        parts.append(f"## [`{stem}`]({page})\n")
        intro = summary_line(sub.docstring)
        if intro:
            parts.append(intro + "\n")
        rows = ["| Name | Summary |", "|---|---|"]
        anchors = heading_anchors(dev_pages[page])
        for name in names:
            entry = resolved[name]
            anchor = anchors[f"`_helpers.{name}`"]
            rows.append(
                f"| [`{name}`]({page}#{anchor}) | {summary_line(entry.docstring)} |"
            )
        parts.append("\n".join(rows) + "\n")
    return "\n".join(parts)


def render_landing(
    api_pages: list[tuple[str, str]],
    dev_pages: list[str],
    version: str,
    commit: str | None,
) -> str:
    parts = [
        _header("API reference", version, commit),
        "**API** lists the public names of every area: functions, classes with their "
        "public methods and fields, and UPPER_CASE constants. A module with `__all__` "
        "shows exactly what it exports. Modules whose file name starts with `_` are "
        "internal and left out.\n",
        "**Developer reference** lists the whole import surface of the shared runner "
        f"helpers, `{HELPERS}`, underscore names included, one page per submodule. "
        "The underscore functions inside individual runners are not documented: "
        "each is one stage's implementation detail.\n",
        "Signatures come from the code, so they are always current at publish time. "
        "The prose is each docstring, unchanged, with an `Args:` section shown as a "
        "list.\n",
        "## API\n",
        "\n".join(f"- [[{title}|{page}]]" for page, title in api_pages) + "\n",
        "## Developer reference\n",
        "\n".join(
            f"- [[_helpers.{p.removeprefix(DEV_PAGE_PREFIX)}|{p}]]" for p in dev_pages
        )
        + "\n",
    ]
    return "\n".join(parts)


def render_sidebar_block(api_pages: list[tuple[str, str]], dev_pages: list[str]) -> str:
    lines = ["", "**API reference**", f"- [[Overview|{LANDING_PAGE}]]"]
    lines += [f"- [[{title}|{page}]]" for page, title in api_pages]
    lines += ["", "**Developer reference**"]
    lines += [
        f"- [[_helpers.{p.removeprefix(DEV_PAGE_PREFIX)}|{p}]]" for p in dev_pages
    ]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------
# Building
# --------------------------------------------------------------------------------


def _page_for(module: Module) -> str | None:
    rel = module.relative
    for page, _title, prefixes in API_PAGES:
        for prefix in prefixes:
            if prefix == "":
                if "." not in rel and rel:
                    return page
            elif rel == prefix or rel.startswith(prefix + "."):
                return page
    return None


def _version(src: Path) -> str:
    init = (src / PACKAGE / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', init)
    return m.group(1) if m else "unknown"


def build_pages(src: Path = SRC, commit: str | None = None) -> dict[str, str]:
    """Every generated page, name -> markdown. Pure: writes nothing."""
    version = _version(src)
    package = load_package(src)
    modules = [module_from_griffe(m) for m in iter_griffe_modules(package)]
    by_page: dict[str, list[Module]] = {page: [] for page, _t, _p in API_PAGES}
    for module in modules:
        if is_private_module(module):
            continue
        page = _page_for(module)
        if page is None or not api_entries(module) and not module.docstring:
            continue
        by_page[page].append(module)

    pages: dict[str, str] = {}
    api_index: list[tuple[str, str]] = []
    for page, title, _prefixes in API_PAGES:
        mods = [m for m in by_page[page] if api_entries(m)]
        if not mods:
            continue
        pages[page] = render_api_page(title, mods, version, commit)
        api_index.append((page, title))

    surface = helpers_surface(src, package)
    submodules = {m.path.stem: m for m in modules if m.name.startswith(HELPERS + ".")}
    missing = sorted({s for s in surface.values()} - set(submodules))
    if missing:
        raise SystemExit(f"_SUBMODULE_FOR names unknown submodules: {missing}")
    resolved = resolve_helpers(package, surface)
    dev_pages: list[str] = []
    for stem in sorted(set(surface.values())):
        names = sorted(n for n, s in surface.items() if s == stem)
        page = dev_page_name(stem)
        pages[page] = render_dev_page(
            submodules[stem], names, version, commit, resolved
        )
        dev_pages.append(page)
    pages[HELPERS_INDEX_PAGE] = render_helpers_index(
        surface, submodules, resolved, pages, version, commit
    )
    api_index.insert(
        [p for p, _t in api_index].index("API-Runners") + 1,
        (HELPERS_INDEX_PAGE, "Runner helpers"),
    )
    pages[LANDING_PAGE] = render_landing(api_index, dev_pages, version, commit)
    pages["__sidebar_block__"] = render_sidebar_block(api_index, dev_pages)
    return pages


def undocumented_public_names(src: Path = SRC) -> list[str]:
    """Top-level public functions and classes the API section shows with no
    docstring -- the set the repository's docstring ratchet lets only shrink."""
    out: list[str] = []
    package = load_package(src)
    for module in (module_from_griffe(m) for m in iter_griffe_modules(package)):
        if is_private_module(module) or _page_for(module) is None:
            continue
        for entry in api_entries(module):
            if entry.kind in ("function", "class") and not entry.docstring:
                out.append(f"{module.name}.{entry.name}")
    # The public names of _helpers' import surface, which API-Runner-Helpers indexes.
    resolved = resolve_helpers(package, helpers_surface(src, package))
    for name, entry in resolved.items():
        if name.startswith("_") or entry.kind not in ("function", "class"):
            continue
        if not entry.docstring:
            out.append(f"{HELPERS}.{name}")
    return sorted(set(out))


def public_functions_without_args(src: Path = SRC) -> list[str]:
    """Documented public functions with parameters but no ``Args:`` section -- the
    set the repository's ``Args:`` ratchet lets only shrink.

    The same scope as ``undocumented_public_names`` (the API section's top-level
    functions and the public names of ``_helpers``' import surface). A function with
    no docstring at all is that ratchet's, so one that leaves it arrives with
    ``Args:``.
    """
    out: list[str] = []
    package = load_package(src)
    for griffe_module in iter_griffe_modules(package):
        module = module_from_griffe(griffe_module)
        if is_private_module(module) or _page_for(module) is None:
            continue
        for entry in api_entries(module):
            function = griffe_module.members[entry.name]
            if _needs_args(function):
                out.append(f"{module.name}.{entry.name}")
    surface = helpers_surface(src, package)
    for name, target in helpers_targets(package, surface).items():
        if not name.startswith("_") and _needs_args(target):
            out.append(f"{HELPERS}.{name}")
    return sorted(set(out))


def _needs_args(obj: griffe.Object | griffe.Alias) -> bool:
    return (
        isinstance(obj, griffe.Function)
        and not obj.is_alias
        and obj.docstring is not None
        and bool(signature_parameters(obj))
        and documented_parameters(obj.docstring) is None
    )


def published_callables(src: Path = SRC) -> set[str]:
    """The dotted path, where it is defined, of every function and method the
    reference prints a docstring for."""
    out: set[str] = set()
    package = load_package(src)
    shown: list[griffe.Object | griffe.Alias] = []
    for griffe_module in iter_griffe_modules(package):
        module = module_from_griffe(griffe_module)
        if is_private_module(module) or _page_for(module) is None:
            continue
        shown += [griffe_module.members[e.name] for e in api_entries(module)]
    shown += helpers_targets(package, helpers_surface(src, package)).values()
    for obj in shown:
        if isinstance(obj, griffe.Function):
            out.add(obj.path)
        elif isinstance(obj, griffe.Class):
            out |= {
                f"{obj.path}.{name}"
                for name, member in obj.members.items()
                if not name.startswith("_")
                and (
                    isinstance(member, griffe.Function)
                    or (isinstance(member, griffe.Attribute) and _is_property(member))
                )
            }
    return out


def unplaced_modules(src: Path = SRC) -> list[str]:
    """Public modules with API names that no ``API_PAGES`` entry collects -- a new
    subpackage would otherwise vanish from the reference and the ratchet silently."""
    return sorted(
        m.name
        for m in read_package(src)
        if not is_private_module(m) and api_entries(m) and _page_for(m) is None
    )


def all_defined_names(src: Path = SRC) -> set[str]:
    """Every function, method and class name defined anywhere in the package."""
    names: set[str] = set()
    for path in sorted((src / PACKAGE).rglob("*.py")):
        if "notebooks" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
    return names


def heading_anchors(markdown: str) -> dict[str, str]:
    """Heading text -> the anchor GitHub gives it, in page order.

    GitHub suffixes a repeated slug ``-1``, ``-2``, ...: ``STAGE_REQUIREMENTS`` and
    ``stage_requirements`` in one module slug alike, so the second gets ``-1``.
    """
    out: dict[str, str] = {}
    seen: dict[str, int] = {}
    in_fence = False
    for line in markdown.splitlines():
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not re.match(r"#{1,6} ", line):
            continue
        text = line.lstrip("#").strip()
        slug = github_slug(text)
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        out.setdefault(text, slug if count == 0 else f"{slug}-{count}")
    return out


def headings(markdown: str) -> set[str]:
    """The anchors a page's headings produce."""
    return set(heading_anchors(markdown).values())


def _refuse_out_dir(out: Path) -> None:
    resolved = out.resolve()
    if resolved == REPO or REPO in resolved.parents:
        raise SystemExit(
            f"--out {out} is inside the repository. The API pages are generated at "
            "publish time and never committed; write them to the wiki clone or a "
            "temp dir."
        )


def is_generated_name(stem: str) -> bool:
    """A page name this generator owns. Hand-written pages may not use one."""
    return (
        stem == LANDING_PAGE
        or stem.startswith(f"{LANDING_PAGE}-")
        or stem.startswith(DEV_PAGE_PREFIX)
    )


def write_pages(pages: dict[str, str], out: Path, sidebar: Path | None) -> list[Path]:
    """Write the pages, and delete any generated page in ``out`` this build did not
    write: a module that went away must not leave its page published."""
    _refuse_out_dir(out)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.md"):
        if is_generated_name(old.stem) and old.stem not in pages:
            old.unlink()
    written: list[Path] = []
    for name, text in pages.items():
        if name == "__sidebar_block__":
            continue
        path = out / f"{name}.md"
        path.write_text(text, encoding="utf-8")
        written.append(path)
    if sidebar is not None:
        base = sidebar.read_text(encoding="utf-8").rstrip("\n") + "\n"
        path = out / "_Sidebar.md"
        path.write_text(base + pages["__sidebar_block__"], encoding="utf-8")
        written.append(path)
    return written


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="directory to write the pages into (never inside the repo)",
    )
    parser.add_argument(
        "--sidebar",
        type=Path,
        help="the committed wiki/_Sidebar.md; writes it with the API block appended",
    )
    parser.add_argument(
        "--commit", help="commit to name on every page (e.g. git describe)"
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    pages = build_pages(commit=args.commit)
    written = write_pages(pages, args.out, args.sidebar)
    print(f"wrote {len(written)} pages to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
