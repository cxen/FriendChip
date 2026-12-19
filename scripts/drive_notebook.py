#!/usr/bin/env python3
"""Run a marimo notebook to completion and report what every cell produced.

Why this exists
---------------
Neither check this repo used to name for the notebook templates executes them
all. ``marimo check --strict`` reads cell dataflow and runs nothing. ``marimo
export html`` does run cells, but the three templates show their panels through
``mo.ui.tabs(..., lazy=True)``, so it renders only the OPEN tab — a clean 484 KB
export of ``study_explore.py`` held zero chart specs. Grepping that export also
finds strings in the embedded notebook SOURCE, so it looks like it proves
something when it proves nothing.

``app.run()`` evaluates every cell. This script drives it, the way the kernel
runs a notebook (below), and reports:

* any cell that raised, and any definition that IS an exception;
* any lazy panel that raised when loaded (see below);
* every Altair chart, with each layer's mark, ``filled``, x field/type/title and
  y title — and any chart whose ``.to_dict()`` raises.

It exits non-zero on any raise, so it can gate a change.

The environment is built from the notebook's OWN PEP 723 header and nothing
else. A convenient superset would stop proving the header: the first attempt at
this lacked scipy, which ``unified_explore.py`` declares, and a local install
would have hidden it the other way round. ``--sandbox`` exists for exactly this
property, and this keeps it.

What the kernel does that ``app.run()`` does not
------------------------------------------------
``app.run()`` runs every cell in one namespace and stops there. The kernel
behind ``marimo edit``, ``marimo run`` and ``marimo export`` does two more
things, and a notebook that passes ``app.run()`` can fail on either. This script
does both, with marimo's own data, while it drives the app:

* **It drops a cell's private names once the cell ends.** The kernel deletes
  every ``_x`` a cell binds except those a function, lambda or class of that
  cell closes over (the compiled cell's ``temporaries`` minus its
  ``closed_over_temporaries``). A nested function that reads a ``_x`` bound
  BELOW it is not counted as closing over it, so a public function calling it
  from another cell raises ``Name _x is not defined`` under the kernel while
  ``app.run()``, which keeps every name, ran clean.
* **It loads every ``mo.lazy``**, which is what ``mo.ui.tabs(..., lazy=True)``
  wraps each tab in. In the app a lazy panel is rendered only when its tab is
  opened, through marimo's function-call path, with the creating cell as the
  running cell; ``marimo export html`` renders the open tab and nothing else.
  Each lazy is loaded right after its cell has run and its private names have
  been dropped, with that cell as the running cell, so a panel that cannot be
  rendered, or a callback that reads a widget's ``.value`` in the cell that
  created it, is reported as a raise.

Both lean on marimo internals (the compiled cell's attributes, the lazy
element's loader); if one moves, the run fails with an AttributeError or an
ImportError rather than silently drifting from the kernel.

What it CANNOT see
------------------
What a chart LOOKS like: level order, a clipped title, an empty panel. Render
and look at the figures for that (rasterise the Vega-Lite specs of a
``marimo export html``). Nor anything that happens only on a user's interaction: every cell runs
once with each widget at its default, so a failure that needs a changed
dropdown or a pressed button is not reached.

Usage
-----
    python3 scripts/drive_notebook.py                        # the three templates
    python3 scripts/drive_notebook.py <exp>/explore.py       # an installed copy
    python3 scripts/drive_notebook.py <nb> --show tab4_content

A template run from ``src/`` reads its own directory as the data root, so it
exercises the empty states. Point it at an INSTALLED copy (the one ``install_
notebook`` put in an experiment or study directory) to drive it over real data;
``app.run()`` reads that data and writes nothing.

Needs ``uv`` on PATH and nothing else — stdlib only, no pixi env: marimo is a
global tool here, not a FriendChip dependency.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = tuple(
    ROOT / "src" / "friendchip" / "notebooks" / name
    for name in ("explore.py", "unified_explore.py", "study_explore.py")
)

_HEADER_RE = re.compile(r"(?ms)^# /// script\s*$\n(.*?)^# ///\s*$")


def header(path: Path) -> tuple[list[str], str]:
    """(dependencies, requires-python) from the notebook's PEP 723 block.

    Raises ValueError when there is no block or it lists no dependencies: a
    notebook with no header cannot be run the way `--sandbox` runs it, and
    guessing its dependencies is exactly what this script must not do.
    """
    match = _HEADER_RE.search(path.read_text(encoding="utf-8"))
    if not match:
        raise ValueError(f"{path}: no PEP 723 `# /// script` block")
    toml = "\n".join(
        line[2:] if line.startswith("# ") else line.lstrip("#")
        for line in match.group(1).splitlines()
    )
    try:
        import tomllib

        data = tomllib.loads(toml)
        deps = [str(d) for d in data.get("dependencies", [])]
        python = str(data.get("requires-python", ">=3.11"))
    except ImportError:  # python < 3.11 running the outer half: parse by hand
        block = re.search(r"dependencies\s*=\s*\[(.*?)\]", toml, re.S)
        deps = re.findall(r'"([^"]+)"', block.group(1)) if block else []
        req = re.search(r'requires-python\s*=\s*"([^"]+)"', toml)
        python = req.group(1) if req else ">=3.11"
    if not deps:
        raise ValueError(f"{path}: the PEP 723 block declares no dependencies")
    return deps, python


def outer(notebooks: list[Path], show: list[str]) -> int:
    """Run each notebook in a fresh uv env built from its own header."""
    if shutil.which("uv") is None:
        print("error: uv is not on PATH (https://docs.astral.sh/uv/)", file=sys.stderr)
        return 2
    worst = 0
    for nb in notebooks:
        try:
            deps, python = header(nb)
        except (OSError, ValueError) as exc:
            print(f"== {nb}\nERROR {exc}", flush=True)
            worst = max(worst, 1)
            continue
        print(f"== {nb}\n   header deps: {', '.join(deps)} (python {python})", flush=True)
        cmd = ["uv", "run", "--no-project", "--python", python]
        for dep in deps:
            cmd += ["--with", dep]
        cmd += ["python", str(Path(__file__).resolve()), "--inner", str(nb)]
        for name in show:
            cmd += ["--show", name]
        # No bytecode: the notebook may sit in a data directory, which a
        # verification run leaves as it found it.
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        rc = subprocess.run(cmd, env=env).returncode
        worst = max(worst, rc)
    return worst


def _layers(spec: dict) -> list[dict]:
    out: list[dict] = []
    for key in ("layer", "hconcat", "vconcat", "concat"):
        for child in spec.get(key) or []:
            out += _layers(child)
    if "mark" in spec:
        out.append(spec)
    return out


def _describe(spec: dict) -> list[str]:
    lines = []
    for layer in _layers(spec):
        mark = layer.get("mark")
        kind = mark.get("type") if isinstance(mark, dict) else mark
        filled = mark.get("filled") if isinstance(mark, dict) else None
        enc = layer.get("encoding") or {}
        x, y = enc.get("x") or {}, enc.get("y") or {}
        lines.append(
            f"      mark={kind} filled={filled} "
            f"x={x.get('field')}:{x.get('type')} x.title={x.get('title')!r} "
            f"y.title={y.get('title')!r}"
        )
    return lines


def _cell_label(cell) -> str:
    """A cell named by what it defines, else by its first line of code."""
    public = sorted(name for name in cell.defs if not name.startswith("_"))
    if public:
        shown = ", ".join(public[:3]) + (", ..." if len(public) > 3 else "")
        return f"the cell defining {shown}"
    first = next((ln.strip() for ln in cell.code.splitlines() if ln.strip()), "")
    return f"the cell starting {first[:60]!r}"


def drop_cell_temporaries(cell, glbls: dict) -> list[str]:
    """Delete the private names the kernel deletes once `cell` has run.

    The kernel's post-execution hook removes ``cell.temporaries -
    cell.closed_over_temporaries`` from the globals; ``app.run()`` does not, so
    without this a private def a public function reads before it is bound
    still resolves here and raises in the app.

    Args:
        cell: marimo's compiled cell (a ``CellImpl``).
        glbls: the namespace the cell ran in.

    Returns:
        The (mangled) names that were bound and are now gone, sorted.
    """
    dropped = sorted(
        name for name in cell.temporaries - cell.closed_over_temporaries
        if name in glbls
    )
    for name in dropped:
        del glbls[name]
    return dropped


class KernelEmulation:
    """What the kernel does after a cell that ``app.run()`` leaves out.

    Installed around marimo's ``Evaluator`` for one run: after each cell it
    drops the cell's private names (``drop_cell_temporaries``), then loads
    every ``mo.lazy`` the cell created, in that cell's execution context, the
    way the app loads a tab when it is opened. A load that raises is recorded
    in ``lazy_failures`` instead of stopping the run, so every panel is tried.
    """

    def __init__(self) -> None:
        self.lazy_loaded = 0
        self.lazy_failures: list[tuple[str, BaseException]] = []
        self._pending: list = []
        self._restore: list = []

    def install(self) -> None:
        from marimo._plugins.stateless.lazy import lazy
        from marimo._runtime.executor import Evaluator

        pending = self._pending
        lazy_init = lazy.__init__
        evaluate_sync = Evaluator.evaluate_sync
        evaluate = Evaluator.evaluate

        def record_lazy(self_, *args, **kwargs):
            lazy_init(self_, *args, **kwargs)
            pending.append(self_)

        emulation = self

        def evaluate_sync_like_the_kernel(self_, cell, glbls):
            result = evaluate_sync(self_, cell, glbls)
            for coroutine in emulation._after_cell(cell, glbls, result):
                emulation._settle(cell, asyncio.run(_capture(coroutine)))
            return result

        async def evaluate_like_the_kernel(self_, cell, glbls):
            result = await evaluate(self_, cell, glbls)
            for coroutine in emulation._after_cell(cell, glbls, result):
                emulation._settle(cell, await _capture(coroutine))
            return result

        lazy.__init__ = record_lazy
        Evaluator.evaluate_sync = evaluate_sync_like_the_kernel
        Evaluator.evaluate = evaluate_like_the_kernel
        self._restore = [
            (lazy, "__init__", lazy_init),
            (Evaluator, "evaluate_sync", evaluate_sync),
            (Evaluator, "evaluate", evaluate),
        ]

    def uninstall(self) -> None:
        for owner, name, original in self._restore:
            setattr(owner, name, original)
        self._restore = []

    def _after_cell(self, cell, glbls, result):
        """Drop the cell's private names, then yield a load per lazy it made.

        A lazy loaded here can build another (a panel holding a lazy), so the
        loop runs until a pass creates none.
        """
        from marimo._runtime.functions import EmptyArgs

        drop_cell_temporaries(cell, glbls)
        if result.exception is not None:
            self._pending.clear()
            return
        while self._pending:
            batch = list(self._pending)
            self._pending.clear()
            for element in batch:
                yield element._load(EmptyArgs())

    def _settle(self, cell, outcome) -> None:
        if isinstance(outcome, BaseException):
            self.lazy_failures.append((_cell_label(cell), outcome))
        else:
            self.lazy_loaded += 1


async def _capture(coroutine):
    """Await `coroutine`, returning its exception instead of raising it."""
    try:
        return await coroutine
    except Exception as exc:  # noqa: BLE001 - diagnostic: a panel that cannot load is the finding
        return exc


def inner(nb: Path, show: list[str]) -> int:
    """Inside the header-built env: run the app and report on its definitions."""
    import altair as alt

    # Render the way the app does. The kernel registers marimo's own output
    # formatters — including the Altair one, which lifts Altair's 5000-row
    # MaxRowsError to 20000 — while `app.run()` in script mode does not. Without
    # this, a 5304-row chart that renders fine in `marimo edit` failed here and
    # was reported as a broken panel (measured 2026-09-21 on the corpus warehouse).
    # Private API, pinned to what the app itself does; if it moves, the import
    # error says so rather than the harness silently drifting from the app.
    from marimo._output.formatters.formatters import register_formatters

    register_formatters()

    # Most charts never reach `defs` as charts: a panel wrapped in mo.vstack is
    # formatted to HTML inside its cell. Record every spec serialised during the
    # run instead, which is what reaches the page (the maintainers' chart audit
    # does the same).
    serialised: list[dict] = []
    original_to_dict = alt.TopLevelMixin.to_dict

    def spy(self, *args, **kwargs):
        result = original_to_dict(self, *args, **kwargs)
        if isinstance(result, dict) and "$schema" in result:
            serialised.append(result)
        return result

    alt.TopLevelMixin.to_dict = spy

    spec = importlib.util.spec_from_file_location("nb_under_test", nb)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["nb_under_test"] = mod
    # Importing the notebook would cache its bytecode in a __pycache__ beside it,
    # inside the experiment or study directory being checked.
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = previous
    kernel = KernelEmulation()
    kernel.install()
    try:
        _outputs, defs = mod.app.run()
    except Exception as exc:  # noqa: BLE001 - boundary: a raising cell IS the finding
        kernel.uninstall()
        _report_lazy(kernel)
        print(f"   RAISE app.run(): {type(exc).__name__}: {exc}")
        # The last exception is often not the cause. A chart that cannot serialise
        # makes Altair's _repr_mimebundle_ try to show its traceback through
        # IPython, which a header-built env does not have — so the run ends in
        # "No module named 'IPython'" and the real error is its __context__.
        seen = {id(exc)}
        cause = exc.__cause__ or exc.__context__
        while cause is not None and id(cause) not in seen:
            seen.add(id(cause))
            print(f"         while handling {type(cause).__name__}: {cause}")
            cause = cause.__cause__ or cause.__context__
        return 1
    kernel.uninstall()

    problems = _report_lazy(kernel)
    charts = 0
    for name in sorted(defs):
        value = defs[name]
        if isinstance(value, BaseException):
            print(f"   RAISE {name} is an exception: {type(value).__name__}: {value}")
            problems += 1
            continue
        chart = value if isinstance(value, alt.TopLevelMixin) else getattr(value, "_chart", None)
        if not isinstance(chart, alt.TopLevelMixin):
            continue
        charts += 1
        try:
            as_dict = chart.to_dict()
        except Exception as exc:  # noqa: BLE001 - diagnostic: a chart that cannot serialise is the finding
            print(f"   RAISE chart {name}.to_dict(): {type(exc).__name__}: {exc}")
            problems += 1
            continue
        print(f"   chart {name}")
        for line in _describe(as_dict):
            print(line)

    alt.TopLevelMixin.to_dict = original_to_dict
    # One chart is serialised more than once — marimo's formatter adds embed
    # options Altair's own pass does not — so a chart is identified by what this
    # report prints about it: its title and the shape of its layers.
    unique: dict[str, dict] = {}
    for d in serialised:
        key = json.dumps([d.get("title"), _describe(d)], sort_keys=True, default=str)
        unique.setdefault(key, d)
    for i, spec_dict in enumerate(unique.values()):
        title = spec_dict.get("title")
        title = title.get("text") if isinstance(title, dict) else title
        print(f"   rendered chart {i}: {title!r}")
        for line in _describe(spec_dict):
            print(line)

    for name in show:
        value = defs.get(name)
        html = getattr(value, "text", None) or str(value)
        print(f"   show {name}: {len(html)} chars, "
              f"<img x{html.count('<img')}, marimo-lazy x{html.count('marimo-lazy')}")

    print(f"   {len(defs)} def(s), {charts} chart def(s), {len(unique)} chart(s) "
          f"rendered, {kernel.lazy_loaded} lazy panel(s) loaded, {problems} raise(s)")
    return 1 if problems else 0


def _report_lazy(kernel: KernelEmulation) -> int:
    """Print each lazy panel that raised when loaded; return how many."""
    for where, exc in kernel.lazy_failures:
        print(f"   RAISE lazy panel created in {where}: {type(exc).__name__}: {exc}")
    return len(kernel.lazy_failures)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("notebooks", nargs="*", type=Path,
                    help="notebooks to run (default: the three templates)")
    ap.add_argument("--show", action="append", default=[],
                    help="print a def's HTML size and lazy-placeholder count")
    ap.add_argument("--inner", type=Path, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.inner:
        return inner(args.inner.resolve(), args.show)
    return outer([p.resolve() for p in (args.notebooks or TEMPLATES)], args.show)


if __name__ == "__main__":
    raise SystemExit(main())
