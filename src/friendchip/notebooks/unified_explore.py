# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "altair",
#     "marimo",
#     "numpy",
#     "polars",
#     "scipy",
#     "vl-convert-python",
# ]
# ///
# Inline PEP 723 metadata so this notebook is self-provisioning: FriendChip no longer
# ships a `marimo` Pixi env, so marimo is expected to be a global tool (e.g.
# `uv tool install marimo`). Run it with --sandbox and uv builds an ephemeral env from
# the list above:
#
#     marimo edit --sandbox unified_explore.py
#
# Any other marimo opens it too: run all cells, and the editor offers to install
# every package above that is missing.
#
# Keep this list in sync with the imports in the cells below — an import that is not
# listed here will fail under --sandbox even though it works in a fat local env.
#
# Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan): a cross-experiment
# growth explorer with averaged growth traces and per-channel Greulich dose-response
# fits. Written for FriendChip from a behaviour specification; see THIRD_PARTY_NOTICES
# in the FriendChip repository.

import marimo

__generated_with = "0.13.0"
app = marimo.App(width="full")


@app.cell
def _():
    import marimo as mo

    return (mo,)


@app.cell(hide_code=True)
def _(mo):
    #: What the Overview tab says first: how to read the page.
    overview_intro = mo.md(
        """
        ### One study, compared across its experiments

        An experiment is named by the folder its dates are in
        (`strain_condition`).

        - **Thick line**: the mean over acquisitions (a date on a microscope).
        - **Faint lines**: one per acquisition, its positions averaged.
        - **Dots** (optional): single positions.

        The **Canvas** tab sets traces from any configuration side by side.
        """
    )
    return (overview_intro,)


@app.cell(hide_code=True)
def _():
    import hashlib
    import json
    import re
    import warnings
    from pathlib import Path

    import altair as alt
    import numpy as np
    import polars as pl
    from scipy.optimize import OptimizeWarning, curve_fit

    # A mean of nothing, a 0/0 baseline and a covariance the optimiser cannot
    # estimate all warn; each is handled where it lands (null, NaN, a status).
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    warnings.filterwarnings("ignore", category=OptimizeWarning)

    #: COLOUR FOLLOWS IDENTITY, never the fluorophore:
    #: purple is the prototroph, yellow the auxotroph (the first by
    #: strain name when there are two), indigo the second auxotroph, whichever
    #: channel carries them; a channel whose role the sheet does not declare
    #: keeps the fluorophore's green/red. The preset is READ from the
    #: aggregate's `expt_config` column (each member's), never picked by the
    #: reader. Copies of `_helpers/scope._get_channel_metadata`, held to it by
    #: `PresetColoursHaveOneSourceTests`. No Phase row, as there: a lower-case
    #: `phase` key matched no channel and was listed in every legend.
    CHANNEL_COLORS = {
        "ProtAux": {"GFP": "#800080", "mCherry": "#B3B300"},  # identity-door: parity copy of scope's preset colours
        "AuxProt": {"GFP": "#B3B300", "mCherry": "#800080"},  # identity-door: parity copy of scope's preset colours
        "AuxAux": {"GFP": "#4D4DB3", "mCherry": "#B3B300"},  # identity-door: parity copy of scope's preset colours
        "AuxAuxSwapped": {"GFP": "#B3B300", "mCherry": "#4D4DB3"},  # identity-door: parity copy of scope's preset colours
        "default": {"GFP": "#00FF00", "mCherry": "#FF0000"},  # identity-door: parity copy of scope's preset colours
    }
    #: The cell type each preset names on each channel (the same table's labels).
    CELL_TYPES = {
        "ProtAux": {"GFP": "Prototroph", "mCherry": "Auxotroph"},  # role-hardcoded: parity copy of scope's preset labels
        "AuxProt": {"GFP": "Auxotroph", "mCherry": "Prototroph"},  # role-hardcoded: parity copy of scope's preset labels
        "AuxAux": {"GFP": "Auxotroph 2", "mCherry": "Auxotroph 1"},  # role-hardcoded: parity copy of scope's preset labels
        "AuxAuxSwapped": {"GFP": "Auxotroph 1", "mCherry": "Auxotroph 2"},  # role-hardcoded: parity copy of scope's preset labels
    }
    #: The rate columns the aggregate may carry; each present one is read as a float.
    RATE_COLUMNS = (
        "growth_rate",
        "growth_rate_all_windows",
        "growth_rate_biomass_weighted_positive_only",
        "growth_rate_biomass_weighted_all_windows",
        "growth_rate_biomass_weighted_whole_channel",
        "growth_rate_cell_number_all_windows",
    )
    #: Columns without which nothing below can be drawn. The level is not here:
    #: `find_level_column` looks for it under its several names.
    MUST_HAVE_COLUMNS = (
        "position",
        "channel",
        "growth_rate",
        "growth_rate_all_windows",
        "strain_condition",
        "date",
        "source_file",
    )
    return (
        CELL_TYPES,
        CHANNEL_COLORS,
        MUST_HAVE_COLUMNS,
        Path,
        RATE_COLUMNS,
        alt,
        curve_fit,
        hashlib,
        json,
        np,
        pl,
        re,
    )


# ─── Ask for what is missing ──────────────────────────────────────
@app.cell(hide_code=True)
def _(mo):
    #: Packages every tab needs.
    REQUIRED_PACKAGES = ("altair", "numpy", "polars", "scipy")
    #: Packages the notebook can open without: module -> (the name marimo turns
    #: into the package to install, the package). `vl_convert` is published as
    #: `vl-convert-python`; under its own name marimo would offer `vl-convert`,
    #: which does not exist.
    OPTIONAL_PACKAGES = {
        "vl_convert": ("vl_convert_python", "vl-convert-python"),
    }

    def _ask_for_packages():
        """Fail, in the editor, when one is missing: marimo opens its install
        prompt only when a cell fails on an import. Nothing reads this cell, so
        the rest of the notebook runs. The app view cannot install: there each
        tab or figure says what it lacks, and this cell says it for a package
        they all need, where the page would otherwise be blank."""
        import importlib
        import importlib.util

        importlib.invalidate_caches()
        if mo.app_meta().mode != "edit":
            absent = [m for m in REQUIRED_PACKAGES
                      if importlib.util.find_spec(m) is None]
            if not absent:
                return None
            return mo.callout(
                mo.md("This notebook needs "
                      + ", ".join(f"`{m}`" for m in absent)
                      + ", which this marimo does not have. Start it with "
                      "`--sandbox`, or open it once with `marimo edit` and accept "
                      "the prompt to install what is missing."),
                kind="danger",
            )
        missing = [v for module, v in OPTIONAL_PACKAGES.items()
                   if importlib.util.find_spec(module) is None]
        if missing:
            raise ModuleNotFoundError(
                "Not installed: " + ", ".join(package for _, package in missing)
                + ". Install from marimo's prompt, top left: choose uv beside "
                "Install if you installed marimo with uv, and fold the sidebar with "
                "its arrow if it covers the prompt. Only the tabs and downloads that "
                "use them are missing until then.",
                name=missing[0][0],
            )
        return None

    _ask_for_packages()
    return


# ─── The figure door ────────────────────────────────
@app.cell(hide_code=True)
def _(alt, mo):
    # One copy of this cell in each explorer, held equal by `FigureDoorTests`:
    # every figure is shown through `figure()`, which puts its own font slider
    # and its downloads under it.
    #: One range and step for every figure's font slider.
    FONT_SCALE_MIN, FONT_SCALE_MAX, FONT_SCALE_STEP = 50, 200, 5
    #: The base text sizes the slider scales; a size the chart already
    #: configures is scaled instead of replaced.
    FONT_BASE_SIZES = {
        "axis": {"labelFontSize": 11, "titleFontSize": 13},
        "title": {"fontSize": 15, "subtitleFontSize": 12},
        "legend": {"labelFontSize": 11, "titleFontSize": 12},
        "header": {"labelFontSize": 11, "titleFontSize": 12},
        "text": {"fontSize": 11},
    }
    #: The size an exported `width="container"` / `height="container"` figure
    #: is drawn at: outside the page there is no container to fill.
    EXPORT_WIDTH, EXPORT_HEIGHT = 900, 500
    #: PNG pixels per CSS pixel.
    EXPORT_PNG_SCALE = 2
    #: What vl-convert draws, in the order the buttons appear.
    EXPORT_FORMATS = (
        ("png", "image/png"),
        ("svg", "image/svg+xml"),
        ("pdf", "application/pdf"),
        ("html", "text/html"),
    )

    def font_slider():
        """A figure's own font-size control.

        Create it in one cell and hand it to `figure()` in another: a widget
        read in the cell that created it raises, and is inert anyway.
        """
        return mo.ui.slider(
            FONT_SCALE_MIN, FONT_SCALE_MAX, step=FONT_SCALE_STEP, value=100,
            label="Font size (%)", show_value=True,
        )

    def font_px(base, font):
        """A literal `fontSize` (a text mark's) at the figure's slider."""
        return base * (font.value or 100) / 100

    def scale_fonts(chart, font):
        """`chart` with its axis, title, legend, header and text sizes scaled."""
        s = (font.value or 100) / 100
        for key, sizes in FONT_BASE_SIZES.items():
            config = chart.config
            part = (alt.Undefined if config is alt.Undefined
                    else getattr(config, key, alt.Undefined))
            current = {} if part is alt.Undefined else part.to_dict()
            scaled = {k: current.get(k, v) * s for k, v in sizes.items()}
            chart = getattr(chart, f"configure_{key}")(**{**current, **scaled})
        return chart

    def _export_spec(chart):
        """The figure's Vega-Lite spec with its data inline and a fixed size.

        The default data transformer, not marimo's: marimo's points the spec
        at files the running notebook serves, which nothing outside it can read.
        """
        with alt.data_transformers.enable("default", max_rows=None):
            spec = chart.to_dict()

        def _fix(node):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k in ("data", "datasets"):
                        continue
                    if k == "width" and v == "container":
                        node[k] = EXPORT_WIDTH
                    elif k == "height" and v == "container":
                        node[k] = EXPORT_HEIGHT
                    else:
                        _fix(v)
            elif isinstance(node, list):
                for v in node:
                    _fix(v)

        _fix(spec)
        return spec

    def _frames(chart):
        """Each distinct table the figure draws, top level and sub-charts."""
        found, seen = [], set()

        def _walk(c):
            data = getattr(c, "data", alt.Undefined)
            if (data is not alt.Undefined and hasattr(data, "columns")
                    and id(data) not in seen):
                seen.add(id(data))
                found.append(data)
            for attr in ("layer", "hconcat", "vconcat", "concat"):
                subs = getattr(c, attr, alt.Undefined)
                if subs is not alt.Undefined:
                    for sub in subs:
                        _walk(sub)
            spec = getattr(c, "spec", alt.Undefined)
            if spec is not alt.Undefined:
                _walk(spec)

        _walk(chart)
        return found

    def _table_ext(frame):
        """CSV, unless a column is nested (a list or struct has no CSV form)."""
        schema = getattr(frame, "schema", None)
        nested = schema is not None and any(
            getattr(dt, "is_nested", lambda: False)() for dt in schema.values()
        )
        return "json" if nested else "csv"

    def _table_bytes(frame):
        import json

        if _table_ext(frame) == "csv":
            if hasattr(frame, "write_csv"):
                return frame.write_csv().encode()
            return frame.to_csv(index=False).encode()  # atomic-exempt: bytes
        rows = (frame.to_dicts() if hasattr(frame, "to_dicts")
                else frame.to_dict(orient="records"))
        return json.dumps(rows, default=str, indent=1).encode()

    def _data_download(frames, stem):
        if len(frames) == 1:
            return mo.download(
                data=lambda: _table_bytes(frames[0]),
                filename=f"{stem}_data.{_table_ext(frames[0])}", label="Data",
            )

        def _zip():
            import io
            import zipfile

            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for i, frame in enumerate(frames, 1):
                    zf.writestr(f"{stem}_data_{i}.{_table_ext(frame)}",
                                _table_bytes(frame))
            return buf.getvalue()

        return mo.download(
            data=_zip, filename=f"{stem}_data.zip",
            mimetype="application/zip", label="Data",
        )

    def figure_downloads(chart, name):
        """One button per format, each drawn only when it is clicked.

        PNG, SVG, PDF and a stand-alone HTML page come from vl-convert (the
        renderer altair itself saves with); the Vega-Lite spec and the tables
        behind the figure need nothing. Without vl-convert the two that need
        nothing are still offered, and the row says what is missing.
        """
        import importlib.util
        import json
        import re

        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name)).strip("_") or "figure"
        buttons = []
        if importlib.util.find_spec("vl_convert") is not None:
            def _convert(kind):
                import vl_convert as vlc

                spec = _export_spec(chart)
                if kind == "png":
                    return vlc.vegalite_to_png(spec, scale=EXPORT_PNG_SCALE)
                if kind == "pdf":
                    return vlc.vegalite_to_pdf(spec)
                if kind == "svg":
                    return vlc.vegalite_to_svg(spec).encode()
                return vlc.vegalite_to_html(spec, bundle=True).encode()

            for kind, mime in EXPORT_FORMATS:
                buttons.append(mo.download(
                    data=lambda k=kind: _convert(k), filename=f"{stem}.{kind}",
                    mimetype=mime, label=kind.upper(),
                ))
        else:
            buttons.append(mo.md(
                "<small>PNG/SVG/PDF/HTML need `vl-convert-python` (start with "
                "`--sandbox`, or install it and run the notebook again)</small>"
            ))
        buttons.append(mo.download(
            data=lambda: json.dumps(_export_spec(chart), indent=1).encode(),
            filename=f"{stem}.vl.json", mimetype="application/json",
            label="Vega-Lite",
        ))
        frames = _frames(chart)
        if frames:
            buttons.append(_data_download(frames, stem))
        return buttons

    def figure(chart, name, font):
        """The one door every chart is shown through.

        `chart` scaled by its own `font` slider (from `font_slider()`, made in
        another cell), with the slider and the downloads in a row under it.
        `name` is the download's file stem: say what and which split.
        """
        scaled = scale_fonts(chart, font)
        return mo.vstack([
            scaled,
            mo.hstack(
                [font, *figure_downloads(scaled, name)],
                justify="start", align="center", gap=0.5, wrap=True,
            ),
        ])

    return figure, font_px, font_slider, scale_fonts


@app.cell(hide_code=True)
def _(Path, json, np, pl, re):
    # KEPT VERBATIM (FriendChip-own): the grouping-axis resolver (13bbf7e L138-254)
    # and the runner-parity verdict helpers (13bbf7e L520-577). Exported so the
    # R4 loader and the R7 fit can call them. `pl` is used only in annotations.
    # ── The grouping axis ────────────────────────────────────────────────────
    # ONE per-position factor, not necessarily a Cm dose — nothing below may assume a
    # numeric level or a `chloramphenicol_concentration` column: the grouping axis
    # may be categorical. Internally `level`; resolved at the read boundary.
    LEVEL_COLUMN = "level"
    LEGACY_LEVEL_COLUMNS = ("chloramphenicol_concentration", "cm_concentration")
    #: COPIED from `_helpers/plotting.CM_CONCENTRATION_UNIT` — a template cannot
    #: import FriendChip, so a parity test holds the two equal. The quantity Cm is
    #: recorded in MICROMOLAR; this said µg/mL over the same numbers, so the dose
    #: axis named a different physical quantity from every runner figure drawn
    #: from the same data.
    CM_CONCENTRATION_UNIT = "µM"
    CM_AXIS = {
        "name": "Cm", "column": "chloramphenicol_concentration",
        "label": f"Chloramphenicol concentration ({CM_CONCENTRATION_UNIT})",
        "short": "Cm", "numeric": True,
        "levels": [], "warnings": [], "unit": CM_CONCENTRATION_UNIT,
    }

    def cm_axis_with_unit(unit, levels, numeric):
        """The legacy Cm axis, honouring a unit the factor profile declares.

        Mirrors `_helpers/factors.axis_label`: the friendly wording is a shortcut
        for ONE unit, so a sheet declaring another (`Cm_mM`) keeps its own label
        rather than having µM asserted over it. The unit used to be DROPPED here
        outright, so even a profile that said mM rendered as the legacy wording.
        """
        declared = (unit or "").strip().replace("\u03bc", "\u00b5")
        if not declared or declared == CM_CONCENTRATION_UNIT:
            return {**CM_AXIS, "levels": levels, "numeric": numeric,
                    "unit": CM_CONCENTRATION_UNIT}
        return {**CM_AXIS, "levels": levels, "numeric": numeric,
                "unit": declared, "label": f"Cm ({declared})"}

    def format_level(value):
        """Display one level. Numeric levels keep their compact old rendering."""
        if value is None:
            return "NA"
        try:
            f = float(value)
        except (TypeError, ValueError):
            return str(value)
        return str(int(f)) if f.is_integer() else f"{f:g}"

    def _axis_from_profile(profile: dict, role: str = "group_by") -> dict | None:
        name = (profile.get("roles") or {}).get(role)
        entry = (profile.get("factors") or {}).get(name) if name else None
        if not name or entry is None:
            return None
        unit = entry.get("unit")
        quantity = name[: name.rindex("_")] if unit and "_" in name else name
        slug = re.sub(r"[^0-9a-zA-Z]+", "_", quantity.strip().lower()).strip("_")
        levels = list(entry.get("levels") or [])
        numeric = bool(entry.get("numeric"))
        if slug in ("", "cm", "chloramphenicol"):  # lab-term-exempt: the default Cm axis alias
            return cm_axis_with_unit(unit, levels, numeric)
        return {
            "name": name, "column": slug, "short": quantity,
            "label": f"{quantity} ({unit})" if unit else quantity,
            "numeric": numeric, "levels": levels, "warnings": [],
        }

    def _profile_path(source_file) -> Path | None:
        """A root's ``factors.json``, at the table's nearest
        ``Growth_rates_analysis`` ancestor: the scope layout puts the table in
        ``<scope>/`` and keeps experiment-level tables at the root (looking
        only beside it fell back to the Cm axis on every scope-layout study)."""
        path = Path(str(source_file))
        for folder in path.parents:
            if folder.name == "Growth_rates_analysis":
                profile = folder / "factors.json"
                return profile if profile.is_file() else None
        return None

    def resolve_axis(data: pl.DataFrame) -> dict:
        """The study's grouping axis, from each root's own ``factors.json``.

        `growth_aggregate` writes the axis column named after the bound factor,
        so its NAME alone cannot say whether the levels are numeric — a
        categorical column of "0"/"4"/"8" would look like a dose. `factors.json`
        sits at each root's `Growth_rates_analysis/`, which `source_file` in the
        aggregate leads to (`_profile_path`).

        Roots are read in path order and the levels of roots bound to one axis
        are united in that order, so the declared level order no longer depends
        on an unordered `unique()`. Pooling roots that varied
        DIFFERENT factors is meaningless, so a disagreement is reported rather
        than silently resolved to the first one, as is a resolved axis the
        aggregate's own `axis_factor` column does not name.
        """
        if data.is_empty() or "source_file" not in data.columns:
            return dict(CM_AXIS)
        resolved: dict[str, dict] = {}
        sources = sorted(str(s) for s in data["source_file"].drop_nulls().unique().to_list())
        for src in sources:
            profile_path = _profile_path(src)
            if profile_path is None:
                continue
            try:
                profile = json.loads(profile_path.read_text())
                axis = _axis_from_profile(profile)
            except (OSError, ValueError):
                continue
            if axis is None:
                continue
            # The factor's own name, which `axis_factor` carries; the Cm axis
            # renames it ("Cm"), so the cross-check below cannot use axis["name"].
            axis = {**axis, "factor": (profile.get("roles") or {}).get("group_by")}
            seen = resolved.get(axis["name"])
            if seen is None:
                resolved[axis["name"]] = axis
            else:
                merged = list(seen["levels"])
                merged += [lv for lv in axis["levels"] if lv not in merged]
                resolved[axis["name"]] = {**seen, "levels": merged}
        if not resolved:
            # A pre-F2 study: `growth_aggregate` merged the legacy Cm table, so
            # the Cm axis is what the file actually carries.
            return dict(CM_AXIS)
        axis = resolved[sorted(resolved)[0]]
        warnings = list(axis.get("warnings") or [])
        if len(resolved) > 1:
            warnings.append(
                "The aggregated experiments are grouped by DIFFERENT factors "
                f"({', '.join(sorted(resolved))}). Traces below are drawn "
                f"against '{axis['name']}' only; roots bound to another factor "
                "have no level here and will drop out. Re-aggregate roots that "
                "share one axis."
            )
        if "axis_factor" in data.columns:
            named = sorted(
                str(v) for v in data["axis_factor"].drop_nulls().unique().to_list()
            )
            if named and axis.get("factor") not in named:
                warnings.append(
                    f"The members' factors.json bind '{axis.get('factor')}', but the "
                    f"aggregate's axis_factor column says {', '.join(named)}: "
                    "re-aggregate the study."
                )
        return {**axis, "warnings": warnings}

    def find_level_column(data: pl.DataFrame, axis: dict) -> str | None:
        """The column holding the level — the aggregate's own `level` FIRST.

        `growth_aggregate` writes both the bound factor's column (`medium`,
        `antibiotic_um`) and the canonical `level`. Preferring the factor's
        column renamed `medium` onto an existing `level` and polars refused the
        frame ("column 'level' is duplicate") — so every study grouped by a
        categorical factor opened to an error and no chart. Only an aggregate
        written before the `level` column existed lacks it, and there
        the factor column or a legacy Cm column is the right fallback.
        """
        for c in (LEVEL_COLUMN, axis["column"], *LEGACY_LEVEL_COLUMNS):
            if c in data.columns:
                return c
        return None

    # ── The dose ───────────────────────────────────────────────────
    #
    # The Greulich fit and the normalise-to-zero read the members' DOSE binding, `dose`
    # (the level) + `dose_factor` (its name), never `level`: the two roles may bind
    # different factors. COPIED from `_helpers/factors` (`DOSE_LEVEL_COLUMN`,
    # `resolve_pooled_dose`, `levels_are_dose`) and `growth_model` (`_NO_DOSE_REASON`,
    # `_PRE_DOSE_AGGREGATE_NOTE`, the not-a-dose reason), and held to them by
    # `StudyDoseParityTests`.
    DOSE_LEVEL_COLUMN = "dose"
    DOSE_FACTOR_COLUMN = "dose_factor"
    _NO_DOSE_REASON = (
        "no numeric dose axis is bound — a dose-response fit does not apply"
    )
    _PRE_DOSE_AGGREGATE_NOTE = (
        "this aggregate has no dose columns (dose, dose_factor), so its grouping level "
        "is fitted as the dose, which is wrong where a member binds two factors; "
        "re-run `friendchip aggregate`"
    )

    def levels_are_dose(values) -> bool:
        """Ordered numeric levels WITH a zero — `factors.levels_are_dose`."""
        seen_zero = False
        n = 0
        for v in values:
            if v is None:
                return False
            try:
                f = float(v)
            except (TypeError, ValueError):
                return False
            if f != f:  # NaN
                return False
            n += 1
            if f == 0.0:
                seen_zero = True
        return bool(n) and seen_zero

    def pooled_dose_verdict(member_factors, missing):
        """`(factor, unbound, refusal)` — `factors.resolve_pooled_dose`'s answer,
        its raise as `refusal` (the message, word for word).

        `member_factors` maps each acquisition (`date[/microscope]`) to the
        `dose_factor` texts its rows carry, `""` for a blank; `missing` lists the
        `date[/microscope]/PosNN` whose dose level is blank, once each, in row
        order. Members binding different factors, a factor named on some of a
        member's rows only, and a bound factor with a blank level are refused;
        `unbound` names the members binding none.
        """
        bound = {
            member: sorted({n for n in names if n})
            for member, names in member_factors.items()
        }
        names = sorted({n for found in bound.values() for n in found})
        if len(names) > 1:
            listing = "; ".join(
                f"{member}: {', '.join(found) or 'none'}"
                for member, found in sorted(bound.items())
            )
            return None, [], (
                "The aggregated experiments bind different dose factors "
                f"(analysis.factors.dose): {listing}. One dose-response curve "
                "through two treatments is not a comparison: aggregate the "
                "experiments that bind the same dose apart."
            )
        unbound = sorted(
            member for member, found in member_factors.items() if "" in found
        )
        if not names:
            return None, unbound, None
        if unbound:
            mixed = [m for m in unbound if bound.get(m)]
            if mixed:
                return None, [], (
                    f"{', '.join(mixed)}: the dose factor {names[0]!r} is recorded "
                    "on some rows and not on others; re-run `friendchip aggregate`."
                )
            return names[0], unbound, None
        if missing:
            shown = ", ".join(missing[:10]) + (" …" if len(missing) > 10 else "")
            return None, [], (
                f"The dose factor {names[0]!r} has no level for {len(missing)} "
                f"position(s): {shown}. A dose-response fit would silently drop "
                "them; complete the sample sheet and re-run growth_analysis and "
                "`friendchip aggregate`."
            )
        return names[0], [], None

    def not_a_dose_reason(factor, unbound, refusal, levels):
        """Why the study has no dose to fit, in `growth_model`'s words, or None
        when `levels` (the dose column, nulls dropped) are a dose."""
        if refusal:
            return refusal
        if factor is None or unbound:
            listed = f" ({', '.join(unbound)}: no factor bound to analysis.factors.dose)"
            return _NO_DOSE_REASON + (listed if unbound else "")
        if not levels_are_dose(levels):
            return (
                f"the dose factor {factor!r} is not a dose (a Greulich fit needs "
                "ordered numeric levels including a zero, because every curve is "
                "normalised to the zero-dose mean)"
            )
        return None

    #: A chamber (a second crop cut out of one image): chamber k of
    #: image PosNN is named `PosNN-kk` (`Pos04-02`) and numbered 10000 + NN x 100
    #: + k (10402). A template cannot import FriendChip, so these are copies of
    #: `io.names.position_name` and `parse_position_index`, held to them by
    #: `PositionNameParityTests`. Every position name this notebook spells from
    #: a number, or reads back to one, goes through them: `f"Pos{n:02d}"` is
    #: `Pos10402` for a chamber, and a trailing-digit parse reads `Pos04-02` as 2.
    def position_name(number):
        """`Pos03` from 3, `Pos04-02` from 10402 (a copy of `io.names.position_name`)."""
        n = int(number)
        image, k = divmod(n - 10000, 100)
        if n >= 10000 and 0 < image <= 99 and 0 < k <= 99:
            return f"Pos{image:02d}-{k:02d}"
        return f"Pos{n:02d}"

    def position_number(name):
        """3 from `Pos03`, 10402 from `Pos04-02`, None for no number (a copy of
        `io.names.parse_position_index`): a dash tail no chamber has
        (`Pos100-02`) is None, never another position's number. A bare decimal
        is a number a float column wrote: `"2.0"` is 2, `"1.5"` None."""
        import re as _door_re

        text = str(name).strip()
        dashed = _door_re.search(r"(?i)pos(?:ition)?\s*(\d+)-(\d+)$", text)
        if dashed is not None:
            image, k = int(dashed.group(1)), int(dashed.group(2))
            if 0 < image <= 99 and 0 < k <= 99:
                return 10000 + image * 100 + k
            return None
        decimal = _door_re.fullmatch(r"(\d+)\.(\d+)", text)
        if decimal is not None:
            return None if decimal.group(2).strip("0") else int(decimal.group(1))
        m = _door_re.search(r"(\d+)$", text)
        return int(m.group(1)) if m else None

    def _position_name(value):
        """`"Pos02"` from `2`, `2.0` or `"Pos02"` (`"Pos04-02"` from a chamber's
        10402), as the runner names one; `""` for no position."""
        if value is None:
            return ""
        if isinstance(value, int | float) and not isinstance(value, bool):
            return position_name(value) if value == value else ""
        number = position_number(value)
        return position_name(number) if number is not None else str(value)

    def resolve_dose_axis(data: pl.DataFrame, axis: dict) -> dict:
        """The axis the dose views read: the grouping axis's dict shape plus
        `column` (where the dose is), `reason` (why there is no dose to fit,
        else None) and `note` (said on the page, else None).

        An aggregate written before the dose columns keeps the old reading, its
        grouping level as the dose, and says so (`_PRE_DOSE_AGGREGATE_NOTE`, as
        the runner does wherever `axis_factor` is present). Otherwise the
        members' one dose factor, its label from their `factors.json`.

        `data` is ONE scope's rows past the data-quality and sparse-cell gates,
        the frame `growth_model` resolves a study's dose on: a member those
        gates leave out does not vote.
        """
        if DOSE_FACTOR_COLUMN not in data.columns or DOSE_LEVEL_COLUMN not in data.columns:
            reason = None if axis["numeric"] else (
                f"`{axis['short']}` is categorical: a curve through level names "
                "is meaningless"
            )
            note = _PRE_DOSE_AGGREGATE_NOTE if "axis_factor" in data.columns else None
            return {**axis, "column": LEVEL_COLUMN, "reason": reason, "note": note}
        keys = [c for c in ("date", "microscope") if c in data.columns]
        text = data.select(
            *[pl.col(c).cast(pl.String).fill_null("").str.strip_chars() for c in keys],
            pl.col("position"),
            pl.col(DOSE_FACTOR_COLUMN).cast(pl.String).fill_null("")
            .str.strip_chars().alias("_factor"),
            pl.col(DOSE_LEVEL_COLUMN).cast(pl.String).fill_null("")
            .str.strip_chars().alias("_level"),
        )
        member_factors: dict = {}
        missing: list = []
        for r in text.iter_rows(named=True):
            member = "/".join(r[c] for c in keys if r[c]) or "(unnamed row)"
            member_factors.setdefault(member, set()).add(r["_factor"])
            if not r["_level"]:
                where = "/".join(p for p in (member, _position_name(r["position"])) if p)
                if where not in missing:
                    missing.append(where)
        factor, unbound, refusal = pooled_dose_verdict(member_factors, missing)
        levels = data[DOSE_LEVEL_COLUMN].drop_nulls().to_list() if factor else []
        reason = not_a_dose_reason(factor, unbound, refusal, levels)
        found = None
        sources = sorted(
            str(s) for s in data["source_file"].drop_nulls().unique().to_list()
        ) if factor and "source_file" in data.columns else []
        for src in sources:
            profile_path = _profile_path(src)
            if profile_path is None:
                continue
            try:
                profile = json.loads(profile_path.read_text())
            except (OSError, ValueError):
                continue
            if (profile.get("roles") or {}).get("dose") == factor:
                found = _axis_from_profile(profile, "dose")
                break
        if found is None:
            # No member's record names it (or no factor at all): the name alone.
            found = _axis_from_profile(
                {"roles": {"dose": factor or "dose"},
                 "factors": {factor or "dose": {}}},
                "dose",
            )
        return {
            **found, "numeric": reason is None, "factor": factor, "warnings": [],
            "column": DOSE_LEVEL_COLUMN, "reason": reason, "note": None,
        }

    #: A dose whose mean normalised growth rebounds more than this fraction of
    #: the level-0 baseline above a prior trough marks the response non-monotone
    #: — `growth_model._MONO_REBOUND_FRAC`, kept in step by the parity test.
    _MONO_REBOUND_FRAC = 0.15

    def check_monotonic(x, y):
        """Is the (x-sorted) dose-response monotone non-increasing within noise?

        The Greulich model is monotone-decreasing BY CONSTRUCTION, so a peak must
        be REFUSED rather than fitted: an interaction between strains can make a
        dose response non-monotone, and forcing an inhibition model through it
        reports an IC50 for an effect running the other way. The
        production runner has refused it since its monotonicity guard;
        this notebook was a
        residual copy that did not, and offered the refused channel a successful
        IC50.
        """
        x = np.asarray(x, dtype=float)
        y = np.asarray(y, dtype=float)
        ys = y[np.argsort(x)]
        if ys.size < 2:
            return True, "monotone (too few points to violate)"
        baseline = float(abs(ys[0])) if np.isfinite(ys[0]) and ys[0] != 0 else 1.0
        tol = _MONO_REBOUND_FRAC * baseline
        running_min = float("inf")
        max_rebound = 0.0
        for yi in ys:
            if not np.isfinite(yi):
                continue
            running_min = min(running_min, yi)
            max_rebound = max(max_rebound, yi - running_min)
        if max_rebound > tol:
            return False, f"rebound {max_rebound:.3g} > {tol:.3g} above a prior trough"
        return True, "monotone-decreasing"

    def fit_status(
        r2, ic50, ic50_se, max_level, misfit=None,
        rho=float("nan"), ic50_ceiling=float("nan"), half=float("nan"),
    ):
        """`(status, usable)` — the production applicability verdict, in order.

        `growth_model` refuses a fit with no dose-response at all (R² ≤ 0), and
        DOWNGRADES rather than refuses one whose IC50 standard error reaches the
        IC50 itself: the 1σ interval then includes zero, so the fit cannot tell
        the potency apart from none. That is an identifiability statement, not a
        quality bar — and R² cannot stand in for it (measured 2026-09-12: 28 of
        66 such fits had a MEDIAN R² of 0.9124). A number past the highest level
        tested is extrapolation, named as such: the half-inhibition dose `half`
        (the potency) and the scale IC50* each on its own, because the half dose
        is never below IC50* and can lie past the top while IC50* does not; the
        runner flags them apart (`half_inhibition_dose_extrapolated`,
        `IC50_extrapolated`). A curve that misses its points
        by more than their SEMs allow (`misfit`, from `lack_of_fit`) is refused.
        A parameter on its fit bound (`rho` in [0.2, 3], `ic50` in [0.01,
        `ic50_ceiling`], within 1e-4 of the span) is unconstrained too, before
        the SE test, and the reason names every cause.
        """
        if not np.isfinite(r2) or r2 <= 0:
            return f"refused: no dose-response (R² = {r2:.3f} ≤ 0)", False
        # The lack-of-fit refusal (`lack_of_fit`'s reason), before the
        # `unconstrained` downgrade — the runner's order.
        if misfit:
            return misfit, False
        beyond = [
            label for label, value in (
                ("the half-inhibition dose", half), ("IC50", ic50),
            )
            if np.isfinite(value) and np.isfinite(max_level)
            and float(value) > float(max_level)
        ]
        extrap = (
            f" (extrapolated: {' and '.join(beyond)} "
            f"{'are' if len(beyond) > 1 else 'is'} beyond the highest level tested)"
            if beyond else ""
        )
        reasons = []
        for name, value, lo, hi in (
            ("rho = lambda0*/lambda0", rho, 0.2, 3.0),
            ("IC50", ic50, 0.01, ic50_ceiling),
        ):
            if not (np.isfinite(value) and np.isfinite(hi)):
                continue
            if abs(value - lo) <= 1e-4 * (hi - lo):
                reasons.append(f"{name} on its lower fit bound ({lo:.3g})")
            elif abs(value - hi) <= 1e-4 * (hi - lo):
                reasons.append(f"{name} on its upper fit bound ({hi:.3g})")
        if np.isfinite(ic50) and not np.isfinite(ic50_se):
            reasons.append(f"IC50 standard error not estimable ({ic50_se:.3g})")
        elif np.isfinite(ic50) and abs(float(ic50_se)) >= abs(float(ic50)):
            reasons.append(
                f"IC50 standard error ({ic50_se:.3g}) >= IC50 ({ic50:.3g})"
            )
        if reasons:
            return f"unconstrained: {'; '.join(reasons)}{extrap}", True
        return f"fit ok{extrap}", True

    def unconstrained_note(status, ic50, ic50_se):
        """The line `growth_model`'s fit figure adds to an unconstrained fit's
        box, whose edge it dashes: why the fit reads ``unconstrained``, with the
        number that earned it. R² alone reads as a good fit there, and the
        curve is drawn, so the box names the cause. A copy of
        `growth_model._unconstrained_text`, held to it by `GreulichParityTests`.
        """
        status = str(status or "")
        ic50 = float("nan") if ic50 is None else float(ic50)
        se = float("nan") if ic50_se is None else float(ic50_se)
        causes = []
        if "fit bound" in status:
            causes.append("on a fit bound")
        if np.isfinite(ic50) and not np.isfinite(se):
            causes.append("SE not estimable")
        elif np.isfinite(ic50) and abs(se) >= abs(ic50):
            causes.append(f"SE {se:.2g} ≥ estimate")
        return "IC50* not constrained: " + ("; ".join(causes) or status)

    return (
        CM_AXIS,
        CM_CONCENTRATION_UNIT,
        LEGACY_LEVEL_COLUMNS,
        LEVEL_COLUMN,
        check_monotonic,
        cm_axis_with_unit,
        find_level_column,
        fit_status,
        format_level,
        position_name,
        position_number,
        resolve_axis,
        resolve_dose_axis,
        unconstrained_note,
    )


@app.cell(hide_code=True)
def _(
    LEVEL_COLUMN,
    LEGACY_LEVEL_COLUMNS,
    MUST_HAVE_COLUMNS,
    RATE_COLUMNS,
    find_level_column,
    pl,
    re,
    resolve_axis,
):
    #: `<strain A>+<strain B>_<carbon source>_<Cm range>` — the pairing
    #: folder's name. It says WHICH strains, never which channel each is on.
    _CONDITION = re.compile(r"([^+_]+)\+([^_]+)_([^_]+)_(.+)")
    _PARSED_COLUMNS = ("strain", "carbon_source", "cm_range", "experiment_label")

    def split_strain_condition(text, identity_strain):
        """`(strain, carbon_source, cm_range, experiment_label)` of one row.

        The strain is the row's own `identity_strain` (the member's identity
        record: what its sample sheet binds to that position and channel) — "" where nothing binds it, never a guess from the
        folder's A+B order (which named the wrong strain for a swapped pair
        and gave Phase rows the second strain). A label that does not follow
        the pattern keeps its own text as the experiment label.
        """
        strain = str(identity_strain or "").strip()
        hit = _CONDITION.fullmatch(text or "")
        if hit is None:
            return strain, "", "", text
        first, second, carbon, span = hit.groups()
        return strain, carbon, span, f"{first} + {second} | {carbon} | {span}"

    def read_aggregate(csv_path):
        """`(rows, axis)` of a `unified_growth_data.csv`; raises when unusable.
        The `dose` column stays as written: its verdict is taken past the gates,
        at the scope door."""
        rows = pl.read_csv(csv_path, infer_schema_length=None)
        missing = sorted(set(MUST_HAVE_COLUMNS) - set(rows.columns))
        if missing:
            raise ValueError(f"Missing required columns: {missing}")
        axis = resolve_axis(rows)
        found = find_level_column(rows, axis)
        if found is None:
            looked = [LEVEL_COLUMN, axis["column"], *LEGACY_LEVEL_COLUMNS]
            raise ValueError(
                f"No level column: looked for {looked}, the file has "
                f"{rows.columns}. Re-run `friendchip aggregate`."
            )
        if rows.schema[found] == pl.Boolean:
            # polars reads a column of only true/false words as Boolean,
            # and the spelling is gone once parsed: the level keeps the text written.
            rows = pl.read_csv(
                csv_path, infer_schema_length=None,
                schema_overrides={found: pl.String},
            )
        if found != LEVEL_COLUMN:
            rows = rows.rename({found: LEVEL_COLUMN})
        # A categorical level stays text: casting it to a number nulls it.
        level_type = pl.Float64 if axis["numeric"] else pl.String
        rows = rows.with_columns(
            pl.col("position").cast(pl.Float64, strict=False),
            *[pl.col(c).cast(pl.String, strict=False)
              for c in ("date", "strain_condition", "channel")],
            pl.col(LEVEL_COLUMN).cast(level_type, strict=False),
            *[pl.col(c).cast(pl.Float64, strict=False)
              for c in RATE_COLUMNS if c in rows.columns],
        )
        seen = {}
        parsed = []
        _strains = (
            rows["identity_strain"].cast(pl.String).fill_null("").to_list()
            if "identity_strain" in rows.columns else [""] * rows.height
        )
        for key in zip(rows["strain_condition"].to_list(), _strains, strict=True):
            if key not in seen:
                seen[key] = split_strain_condition(*key)
            parsed.append(seen[key])
        rows = rows.with_columns([
            pl.Series(name, [p[i] for p in parsed], dtype=pl.String)
            for i, name in enumerate(_PARSED_COLUMNS)
        ])
        # The biological replicate is one ACQUISITION: two instruments imaged
        # on one day are two replicates, so the microscope joins the date.
        if "microscope" in rows.columns:
            instrument = pl.col("microscope").cast(pl.String).str.strip_chars()
            replicate = (
                pl.when(instrument.is_not_null() & (instrument != ""))
                .then(pl.concat_str([pl.col("date"), pl.lit("_"), instrument]))
                .otherwise(pl.col("date"))
            )
            rows = rows.with_columns(replicate.alias("biological_replicate"))
            rows = rows.with_columns(instrument.fill_null("").alias("microscope"))
        else:
            rows = rows.with_columns(pl.col("date").alias("biological_replicate"))
        return (
            rows.sort(["experiment_label", "date", "channel", LEVEL_COLUMN, "position"]),
            axis,
        )

    return (read_aggregate,)


@app.cell(hide_code=True)
def _(CELL_TYPES, CHANNEL_COLORS, json):
    def fluorophore_colour(channel):
        """A channel's own colour, when no preset or identity table names it: its
        fluorophore's, else its name's spectral family's (``Green``, ``mScarlet``,
        ``GFP2``), else grey. A copy of `_helpers.scope.fluorophore_colour` (this
        file cannot import FriendChip); `FluorophoreColourParityTests` holds it to
        production word for word."""
        key = str(channel or "").lower()
        for word, colour in (
            ("gfp", "#00FF00"), ("mcherry", "#FF0000"), ("yfp", "#E6E600"),
            ("cfp", "#00B3E6"), ("bfp", "#3333FF"), ("rfp", "#FF0000"),
            ("tritc", "#FF4D00"), ("fitc", "#00FF00"),
        ):
            if word in key:
                return colour
        words = {
            "blue": "bfp ebfp ebfp2 tagbfp mtagbfp mtagbfp2 azurite sirius mkalama1"
                    " dapi hoechst 405 blue",
            "cyan": "cfp ecfp cerulean mcerulean mcerulean3 mturquoise mturquoise2"
                    " mtfp1 amcyan scfp3a 445 458 cyan",
            "green": "gfp egfp sfgfp msfgfp emerald mneongreen mclover mclover3"
                     " mwasabi azamigreen superfolder yfp eyfp venus mvenus citrine"
                     " mcitrine ypet topaz syfp2 mgfp fitc 488 alexa488 green yellow"
                     " 514",
            "red": "mcherry rfp mrfp mrfp1 dsred dsred2 tdtomato mtomato tomato"
                   " mscarlet mscarleti mscarlet3 mkate mkate2 tagrfp tagrfpt mruby"
                   " mruby2 mruby3 mapple mstrawberry morange morange2 mko mko2"
                   " turborfp mcherry2 tritc txr texas texasred 561 594 cy3 red"
                   " orange",
            "far-red": "mplum mneptune mneptune2 e2crimson mcardinal irfp irfp670"
                       " irfp713 mmaroon1 cy5 640 647 farred",
        }
        family_of = {w: fam for fam, ws in words.items() for w in ws.split()}

        parts, run = [], ""
        for ch in key + " ":
            if ch.isascii() and ch.isalnum():
                run += ch
            elif run:
                parts.append(run)
                run = ""

        def family(parts):
            runs = parts + [a + b for a, b in zip(parts, parts[1:], strict=False)]
            found = {family_of[r] for r in runs if r in family_of}
            return next(iter(found)) if len(found) == 1 else None

        def unnumbered(part):
            # A numbered channel is its fluorophore's (GFP2 -> GFP), but a dye
            # whose number is its name (Cy5) is found first, as written.
            bare = part.rstrip("0123456789")
            return bare if bare != part and bare[-1:].isalpha() else part

        fam = family(parts)
        if fam is None:
            fam = family([unnumbered(p) for p in parts])
        return {
            "blue": "#3333FF", "cyan": "#00B3E6", "green": "#00FF00",
            "red": "#FF0000", "far-red": "#B0006E",
        }.get(fam or "", "#777777")

    def is_fluor_channel(channel):
        """Is ``channel`` a fluorescence channel? A copy of
        `_helpers.scope._is_fluor_channel` (this file cannot import FriendChip),
        held to it by `StudyGreulichGroupsByCellTypeTests`: a word of ONE known
        spectral family (a fluorophore or a filter word) in the name as written,
        with each word's closing number dropped (``GFP2``), or in any one word;
        or the short ``mch``. Phase, DIC and Brightfield are not."""
        import re

        lowered = str(channel).lower()
        if lowered in ("lineage", "meta", "tracking_output"):
            return False
        words = {
            "blue": "bfp ebfp ebfp2 tagbfp mtagbfp mtagbfp2 azurite sirius mkalama1"
                    " dapi hoechst 405 blue",
            "cyan": "cfp ecfp cerulean mcerulean mcerulean3 mturquoise mturquoise2"
                    " mtfp1 amcyan scfp3a 445 458 cyan",
            "green": "gfp egfp sfgfp msfgfp emerald mneongreen mclover mclover3"
                     " mwasabi azamigreen superfolder yfp eyfp venus mvenus citrine"
                     " mcitrine ypet topaz syfp2 mgfp fitc 488 alexa488 green yellow"
                     " 514",
            "red": "mcherry rfp mrfp mrfp1 dsred dsred2 tdtomato mtomato tomato"
                   " mscarlet mscarleti mscarlet3 mkate mkate2 tagrfp tagrfpt mruby"
                   " mruby2 mruby3 mapple mstrawberry morange morange2 mko mko2"
                   " turborfp mcherry2 tritc txr texas texasred 561 594 cy3 red"
                   " orange",
            "far-red": "mplum mneptune mneptune2 e2crimson mcardinal irfp irfp670"
                       " irfp713 mmaroon1 cy5 640 647 farred",
        }
        family_of = {w: fam for fam, ws in words.items() for w in ws.split()}

        def one_family(text):
            parts = [p for p in re.split(r"[^0-9a-z]+", text) if p]
            runs = parts + [a + b for a, b in zip(parts, parts[1:], strict=False)]
            return len({family_of[r] for r in runs if r in family_of}) == 1

        unnumbered = re.sub(r"(?<=[a-z])\d+(?![0-9a-z])", "", lowered)
        single = [w for w in re.split(r"[^0-9a-z]+", unnumbered) if w]
        return (
            any(one_family(t) for t in (lowered, unnumbered, *single))
            or "mch" in single  # acquisition-level: the short mCherry directory name
        )

    #: Phase beside the strains is the chamber average: a copy of
    #: `_helpers.scope.PHASE_COLOUR`, the grey a study's runners draw it in
    #: (`channel_colour`), held to it by `PhaseIsDrawnAsTheRunnersDrawItTests`.
    PHASE_COLOUR = "#7F7F7F"

    def channel_hex(channel, preset):
        """A channel's colour under a preset; Phase, however spelled, the
        chamber average's grey, as in the runners' `channel_colour`; its
        `fluorophore_colour` for any other channel the preset does not name.

        ``preset`` is a preset name, or the members' own identity table
        (``{channel: {"label", "color"}}`` from the aggregate's identity
        columns) — any Culture words and fluorophores."""
        if isinstance(preset, dict):
            own = (preset.get(str(channel)) or {}).get("color")
            if own:
                return own
            preset = "default"
        palette = CHANNEL_COLORS.get(preset, CHANNEL_COLORS["default"])
        found = palette.get(channel)
        if found:
            return found
        if str(channel).lower() == "phase":
            return PHASE_COLOUR
        return fluorophore_colour(channel)

    def cell_type_label(channel, preset="default"):
        """What a legend calls ``channel``: its cell type and fluorophore
        ("Prototroph (GFP)"), "GFP (role not declared)" for a fluorescence
        channel without a binding, and any other channel (Phase, DIC) by its
        own name."""
        ch = str(channel)
        if isinstance(preset, dict):
            own = str((preset.get(ch) or {}).get("label") or "")
            # An unbound channel's own label already names it.
            named = own.lower() == ch.lower() or own.startswith(f"{ch} (")
            return own if own and named else f"{own} ({ch})" if own else ch
        role = CELL_TYPES.get(preset, {}).get(ch)
        if role:
            return f"{role} ({ch})"
        # The runners' rule (`cell_type_of`): any fluorescence
        # channel the binding does not name, never only the two the presets spell.
        if is_fluor_channel(ch):
            return f"{ch} (role not declared)"
        return ch

    def cell_type_label_expr(preset, channels=()):
        """A Vega expression mapping a channel name to its cell-type label: the
        names the preset (or the identity table) spells and ``channels``, the
        page's own, so a legend names every channel as the Cell types control
        does. Any other value on the same scale (a microscope)
        passes through."""
        names = list(preset) if isinstance(preset, dict) else list(
            CHANNEL_COLORS.get(preset, CHANNEL_COLORS["default"])
        )
        names += [str(c) for c in channels if str(c) not in names]
        expr = "datum.label"
        for ch in names:
            expr = (
                f"datum.label === {json.dumps(ch)} ? "
                f"{json.dumps(cell_type_label(ch, preset))} : {expr}"
            )
        return expr

    return (
        PHASE_COLOUR,
        cell_type_label,
        cell_type_label_expr,
        channel_hex,
        fluorophore_colour,
        is_fluor_channel,
    )


@app.cell(hide_code=True)
def _(mo, np, pl):
    #: The keys of one acquisition's trace, and of the average across them.
    _TRACE_KEYS = (
        "strain_condition", "experiment_label", "strain", "carbon_source", "cm_range",
    )

    def positive_baseline(value) -> bool:
        """True where a level-0 mean can normalise a rate: finite AND strictly
        positive. A copy of the runners' `has_positive_baseline` (a template
        cannot import FriendChip), held to it by the maintainers' test suite.
        A negative mean is not a noisy
        denominator: the signed all-windows rate can average below zero, and
        dividing by it reverses the order of the doses."""
        try:
            v = float(value)
        except (TypeError, ValueError):
            return False
        return bool(np.isfinite(v) and v > 0)

    def no_baseline_note(left_out: dict, axis_short: str, consequence: str = ""):
        """`(summary, detail)` markdown naming each group a normalise could not
        divide, with its dose-0 mean (None = no dose-0 value at all);
        `("", "")` when none was left out."""
        if not left_out:
            return "", ""
        n = len(left_out)
        summary = (
            f"**No positive {axis_short}=0 baseline for {n} "
            f"group{'' if n == 1 else 's'}.** Dividing by a zero or negative "
            f"{axis_short}=0 mean would break or reverse the order of the doses."
            + (f" {consequence}" if consequence else "")
        )
        lines = [
            f"- {k}: no {axis_short}=0 value" if v is None
            else f"- {k}: {axis_short}=0 mean {float(v):.3g}"
            for k, v in sorted(left_out.items(), key=lambda kv: str(kv[0]))
        ]
        return summary, "\n".join(lines)

    def no_baseline_callout(left_out, axis_short: str, name=str, consequence: str = ""):
        """A `divide_by_level0` left-out frame as a warning naming each cell type
        (`name(channel)`), condition and acquisition with its dose-0 mean, the
        list folded; None when nothing was left out."""
        groups = {}
        if not left_out.is_empty() and "_base" in left_out.columns:
            cols = [
                c for c in ("channel", "strain_condition", "biological_replicate")
                if c in left_out.columns
            ]
            for r in left_out.select([*cols, "_base"]).unique().iter_rows(named=True):
                label = " · ".join(
                    name(r[c]) if c == "channel" else str(r[c]) for c in cols
                )
                groups[label] = r["_base"]
        summary, detail = no_baseline_note(groups, axis_short, consequence)
        if not summary:
            return None
        return mo.callout(mo.vstack([
            mo.md(summary),
            mo.accordion({f"Which, with the {axis_short}=0 mean": mo.md(detail)}),
        ]), kind="warn")

    def divide_by_level0(data, value, keys, level0):
        """`(rows, left_out)`: `data` divided by each `keys` group's mean of
        `value` over the `level0` rows, as `_normalised`, keeping only the
        groups `positive_baseline` accepts; `left_out` is the other groups'
        rows, each with its level-0 mean in `_base` (null = no level-0 row). The one
        divide by a level-0 mean in this notebook."""
        based = data.with_columns(
            pl.col(value).filter(level0).mean().over(keys).alias("_base")
        )
        ok = pl.Series(
            [positive_baseline(b) for b in based["_base"].to_list()],
            dtype=pl.Boolean,
        )
        rows = based.filter(ok).with_columns(
            (pl.col(value) / pl.col("_base")).alias("_normalised")
        ).drop("_base")
        return rows, based.filter(~ok)

    def with_analysis_value(data, metric, normalise, dose_axis):
        """`(rows, y title, left_out)`: the rows that carry `analysis_value`, the
        plotted number, and the groups normalising left out (empty otherwise).

        Normalising divides by the matched zero-DOSE mean of the same
        condition, acquisition and channel (the `dose` column, which is the
        grouping level only where the members bind one factor to both roles), so it needs `dose_axis` to be a dose, and only by a positive
        mean (`divide_by_level0`).
        """
        matched = ["strain_condition", "biological_replicate", "channel"]
        if metric not in data.columns:
            empty = data.head(0).with_columns(
                pl.lit(None, dtype=pl.Float64).alias("analysis_value")
            )
            return empty, metric, empty.head(0)
        if normalise and dose_axis["numeric"]:
            out, left_out = divide_by_level0(
                data, metric, matched, pl.col("dose") == 0
            )
            out = out.rename({"_normalised": "analysis_value"})
            title = f"{metric} / matched {dose_axis['short']}=0 mean"
        else:
            out = data.with_columns(pl.col(metric).alias("analysis_value"))
            left_out = data.head(0)
            title = metric
        return out.filter(pl.col("analysis_value").is_not_null()), title, left_out

    def per_acquisition(values):
        """One row per acquisition, channel and level: the mean over positions."""
        if values.is_empty():
            return pl.DataFrame()
        keys = [*_TRACE_KEYS, "date", "biological_replicate", "channel", "level"]
        if "microscope" in values.columns:
            keys.append("microscope")
        # Ordered groups, so the mean across acquisitions sums in one fixed
        # order and is the same number on every run.
        return values.group_by(keys, maintain_order=True).agg(
            pl.col("analysis_value").mean().alias("value"),
            pl.col("position").n_unique().alias("n_positions"),
            pl.col("analysis_value").std(ddof=1).alias("std"),
        )

    def across_acquisitions(acq):
        """One row per condition, channel and level: the mean over acquisitions."""
        if acq.is_empty():
            return pl.DataFrame()
        n = pl.col("value").count()
        return acq.group_by([*_TRACE_KEYS, "channel", "level"]).agg(
            pl.col("value").mean().alias("value"),
            pl.col("biological_replicate").n_unique().alias("n_biological_replicates"),
            pl.when(n > 1).then(pl.col("value").std(ddof=1) / n.sqrt())
            .otherwise(None).alias("sem"),
        )

    return (
        across_acquisitions,
        divide_by_level0,
        no_baseline_callout,
        per_acquisition,
        with_analysis_value,
    )


@app.cell(hide_code=True)
def _(
    channel_hex,
    check_monotonic,
    curve_fit,
    divide_by_level0,
    fit_status,
    is_fluor_channel,
    np,
    pl,
):
    # ── Greulich et al. (2015) dose-response ────────────────────────────────
    # A template cannot import FriendChip, so the model is copied here and
    # `GreulichParityTests` executes `greulich_z` against
    # `growth_model._greulich_roots`. It may use only `np` and the two literal
    # constants below.

    #: A polynomial root counts as real when its imaginary part is this small
    #: RELATIVE to its size (an absolute test has no scale).
    _ROOT_IMAG_TOL = 1e-6
    #: Floor on a root's size in that ratio, so z = 0 does not divide by zero.
    _ROOT_SIZE_FLOOR = 1e-12

    def greulich_z(conc, ic50, lam0):
        """Normalised growth z(c) for doses `conc` at IC50* `ic50` and ρ `lam0`.

        `lam0` is the `lambda0_star` column: ρ = λ₀*/λ₀, dimensionless.
        z(0) = 1 by definition. Elsewhere z is the largest root in [0, 1] of
        z³ − z² + (ρ²/4 + cρ/(2·IC50*))·z − ρ²/4, and NaN when the cubic has
        none there — the model makes no prediction, so none is invented.
        """
        doses = np.atleast_1d(np.asarray(conc, dtype=float)).ravel()
        z = np.full(doses.shape, np.nan)
        quarter = 0.25 * lam0**2
        for i, c in enumerate(doses):
            if c == 0.0:
                z[i] = 1.0
                continue
            r = np.roots([1.0, -1.0, quarter + (c / (2 * ic50)) * lam0, -quarter])
            size = np.maximum(np.abs(r), _ROOT_SIZE_FLOOR)
            real = r.real[np.abs(r.imag) / size < _ROOT_IMAG_TOL]
            inside = real[(real >= 0.0) & (real <= 1.0)]
            if inside.size:
                z[i] = inside.max()
        return z

    def _half_inhibition_dose(ic50_star, rho, ceiling=float("inf")):
        """The dose that halves growth: IC50*·(1 + ρ²)/(2ρ), z = 1/2 in the cubic.

        `IC50` is Greulich's concentration SCALE IC50*, not this dose.
        It holds in the bistable band (ρ < 2/(3√3)) too: the fold that ends the
        growing branch satisfies 1 − 2z = ρ²/(4z²), so it lies below z = 1/2 and
        the curve crosses 1/2 before it jumps. The runner reports it there, so
        this copy does too (`GreulichParityTests`). Past
        `ceiling` it is NaN, as the runner's root-finder is past its search
        range (10× the top dose): the curve never halves there.
        """
        half = float(ic50_star * (1 + rho**2) / (2 * rho))
        return half if half <= ceiling else float("nan")

    def half_dose_extrapolated(half, top):
        """`half_inhibition_dose_extrapolated`, the runner's flag: True past the
        top dose, False within it, None (blank) with no half dose.
        The scale IC50* past the top says nothing about it either way."""
        if not (np.isfinite(half) and np.isfinite(top)):
            return None
        return bool(half > top)

    def cell_type_name(channel, identity_label):
        """One row's cell type, the group `growth_model` fits a study by: a copy
        of `factors.cell_type_of`, held to it by
        `StudyGreulichGroupsByCellTypeTests`. The member's `identity_label`;
        unbound, ``<channel> (role not declared)`` on a fluorescence channel, so
        it never pools with a declared type; a label-free channel (Phase, DIC)
        keeps its name."""
        label = "" if identity_label is None or identity_label != identity_label \
            else str(identity_label).strip()
        if label:
            return label
        name = str(channel)
        return f"{name} (role not declared)" if is_fluor_channel(name) else name

    def by_cell_type(rows):
        """``rows`` grouped by cell type, the way a study is (`cell_type_of`):
        ``channel`` becomes `cell_type_name` and the fluorophore moves to
        ``fluor_channel``, so a member imaged the other way round puts its
        prototroph with the others' prototrophs. An aggregate without identity
        columns keeps its channels, as the runner does. Applied once: rows that
        already carry ``fluor_channel`` are returned as they are."""
        if "identity_label" not in rows.columns or "fluor_channel" in rows.columns:
            return rows
        return rows.with_columns(
            pl.col("channel").alias("fluor_channel"),
            pl.struct(
                pl.col("channel").cast(pl.String),
                pl.col("identity_label").cast(pl.String),
            ).map_elements(
                lambda r: cell_type_name(r["channel"], r["identity_label"]),
                return_dtype=pl.String,
            ).alias("channel"),
        )

    def recorded_group_colours(votes):
        """``({group: colour}, note)`` from ``(group, channel, record)`` per member
        and channel, ``record`` being the member's `figure_colours` text. A copy of
        `_helpers.scope.recorded_group_colours` (this file cannot import
        FriendChip), held to it by `RecordedFigureColoursParityTests`: a group
        takes a recorded colour only when every member that says anything records
        that one; where members differ it keeps its usual colour, and the note
        says so."""
        import json
        import re

        seen = {}
        for group, channel, text in votes:
            try:
                record = json.loads(text)
            except (TypeError, ValueError):
                continue
            if not isinstance(record, dict):
                continue
            own = {
                str(ch).lower(): c.upper() for ch, c in record.items()
                if isinstance(c, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", c)
            }
            seen.setdefault(str(group), set()).add(own.get(str(channel).lower(), ""))
        agreed = {g: c for g, cs in seen.items() if len(cs) == 1 for c in cs if c}
        differ = "; ".join(
            f"{g} ({', '.join(c or 'the usual colour' for c in sorted(cs))})"
            for g, cs in sorted(seen.items()) if len(cs) > 1
        )
        return agreed, (
            "Members record different figure colours, so the usual one is drawn: "
            f"{differ}."
        ) if differ else ""

    def follow_recorded_colours(rows):
        """``(rows, note)``: ``rows`` with each cell type's recorded figure colour
        as its `identity_colour`, the colour every view draws it in. A copy of
        the study runners' `_helpers.scope.follow_recorded_colours`, held to it by
        `RecordedFigureColoursParityTests`: read over the WHOLE table, before any
        scope, split or gate, as they do."""
        if not {"figure_colours", "channel"} <= set(rows.columns):
            return rows, ""
        typed = by_cell_type(rows)
        on = "fluor_channel" if "fluor_channel" in typed.columns else "channel"
        agreed, note = recorded_group_colours(
            typed.select("channel", pl.col(on).alias("on"), "figure_colours")
            .unique().iter_rows()
        )
        if not agreed:
            return rows, note
        drawn = pl.Series(
            "identity_colour", [agreed.get(str(g)) for g in typed["channel"]],
            dtype=pl.String,
        )
        if "identity_colour" in rows.columns:
            drawn = drawn.fill_null(rows["identity_colour"].cast(pl.String))
        return rows.with_columns(drawn), note

    def cell_type_colours(pairs):
        """``{cell type: colour}`` from ``(cell type, identity_colour)`` pairs,
        reconciled as the study runners reconcile their members' records: a copy
        of `_helpers.scope.study_type_colours` (this file cannot import
        FriendChip), held to it by `CellTypeLabelsAndColoursMatchTheRunnersTests`. A member numbers its Culture words with no role colour from
        one neutral palette in ITS sheet's order, so where members disagree those
        types are renumbered over the study in sorted type order, skipping a
        colour another type holds; every other type takes the colour its members
        drew it in most often. A type with none is absent, and is drawn in its
        channel's colour."""
        other = ("#E69F00", "#56B4E9", "#009E73", "#D55E00", "#CC79A7", "#0072B2")
        given = {}
        for kind, colour in pairs:
            text = "" if colour is None or colour != colour else str(colour).strip()
            given.setdefault(kind, [])
            if text:
                given[kind].append(text)
        by_upper = {c.upper(): c for c in other}
        out, neutral = {}, {}
        for kind, seen in given.items():
            if not seen:
                continue
            if all(c.upper() in by_upper for c in seen):
                neutral[kind] = {c.upper() for c in seen}
            else:
                out[kind] = max(set(seen), key=lambda c, seen=seen: (seen.count(c), c))
        held = {c.upper() for c in out.values()}
        kept = [next(iter(cs)) for cs in neutral.values() if len(cs) == 1]
        if (len(kept) == len(neutral) and len(set(kept)) == len(kept)
                and not set(kept) & held):
            out.update({k: by_upper[next(iter(cs))] for k, cs in neutral.items()})
            return out
        free = [c for c in other if c.upper() not in held]
        for i, kind in enumerate(sorted(neutral, key=lambda k: str(k).lower())):
            out[kind] = free[i % len(free)] if free else other[0]
        return out

    def study_preset(values, known):
        """The colour preset an aggregate's ``expt_config`` values name: the one
        non-blank value when the members agree on it and ``known`` holds it,
        else ``"default"``. A copy of the study runners' rule
        (`cli.main._expt_config_in`, held to it by
        `AnUncolouredCellTypeKeepsItsChannelsColourTests`): a blank member casts
        no vote, and two members that disagree get no preset, never the most
        common one's."""
        seen = {str(v).strip() for v in values if v is not None and str(v).strip()}
        one = next(iter(seen)) if len(seen) == 1 else ""
        return one if one in known else "default"

    def cell_type_table(typed, preset):
        """``{cell type: {"label", "color"}}`` for rows already through
        `by_cell_type`, every cell type in them listed: its members' identity
        colour, reconciled as the study runners do (`cell_type_colours`), else the colour ``preset`` gives
        the channel most of its rows are on — what `growth_model` draws a type no
        identity record colours in. A type the record does not bind (a blank
        ``identity_label`` on every row: ``<channel> (role not declared)``) on a
        fluorescence channel takes its fluorophore's own colour, never the
        preset's: under a preset naming the roles it was drawn in a role's
        colour (`growth_model._cell_type_style`). A type is never
        coloured by its name, and with every type listed no label reads a cell
        type as a channel."""
        if typed.is_empty() or "fluor_channel" not in typed.columns:
            return {}
        own = cell_type_colours(
            typed.select(
                pl.col("channel").cast(pl.String),
                pl.col("identity_colour").cast(pl.String),
            ).iter_rows()
        ) if "identity_colour" in typed.columns else {}
        counted = (
            typed.select(pl.col("channel").cast(pl.String),
                         pl.col("fluor_channel").cast(pl.String))
            .drop_nulls().group_by(["channel", "fluor_channel"]).len()
            .sort(["channel", "len", "fluor_channel"],
                  descending=[False, True, False])
        )
        channel_of = {}
        for kind, fluor, _n in counted.iter_rows():
            channel_of.setdefault(kind, fluor)
        bound = set(
            typed.filter(
                pl.col("identity_label").cast(pl.String).fill_null("")
                .str.strip_chars() != ""
            )["channel"].cast(pl.String).to_list()
        ) if "identity_label" in typed.columns else set(channel_of)

        def _fallback(kind, fluor):
            unbound = kind not in bound and is_fluor_channel(fluor)
            return channel_hex(fluor, "default" if unbound else preset)

        return {
            kind: {"label": kind,
                   "color": own.get(kind) or _fallback(kind, fluor)}
            for kind, fluor in sorted(channel_of.items())
        }

    #: How a per-level group is named: a copy of `growth_model._LEVEL_GROUP_NAME`,
    #: held to it by `DoseGroupsPerGroupingLevelParityTests`.
    _LEVEL_GROUP_NAME = "{base} [{factor}: {level}]"

    def _blank_cell(value):
        """A missing or blank cell (`growth_model._blank`)."""
        return value is None or value != value or not str(value).strip()

    def group_level_text(value):
        """The text a level is grouped by: a copy of `factors.level_group_label`
        (injective over numbers, a text level verbatim), held to it by
        `DoseGroupsPerGroupingLevelParityTests`."""
        import math

        if value is None:
            return "NA"
        if isinstance(value, float) and math.isnan(value):
            return "NA"
        try:
            number = float(value)
        except (TypeError, ValueError):
            return str(value)
        if math.isnan(number):
            return "NA" if not isinstance(value, str) else repr(number)
        if number.is_integer():
            return str(int(number))
        tidy = f"{number:.3f}".rstrip("0").rstrip(".")
        return tidy if float(tidy) == number else repr(number)

    def dose_group_factor(data, dose_factor):
        """The grouping factor a study's dose-response is fitted WITHIN, or
        None: a copy of `growth_model._grouping_factor_apart_from_dose`, held to
        it by `DoseGroupsPerGroupingLevelParityTests`. The members
        bind ``group_by`` to ONE factor (a medium) other than ``dose_factor``
        (the dose resolved past the gates, `resolve_dose_axis`'s ``factor``),
        and the rows hold more than one of its levels: each level gets its own
        curve. Two grouping factors split nothing."""
        if dose_factor is None or data.is_empty() or not {
            "axis_factor", "level"
        } <= set(data.columns):
            return None

        def factor_name(name):
            # `axis_from_factor_name`: the Cm aliases read as one factor.
            clean = str(name or "").strip()
            alias = not clean or clean.lower() in {"cm", "chloramphenicol"}  # lab-term-exempt: the default Cm axis alias
            return "Cm" if alias else clean

        axes = {
            str(v).strip() for v in data["axis_factor"].to_list() if not _blank_cell(v)
        }
        if len(axes) != 1:
            return None
        axis = factor_name(next(iter(axes)))
        if axis.casefold() == factor_name(dose_factor).casefold():
            return None
        levels = {
            group_level_text(v) for v in data["level"].to_list() if not _blank_cell(v)
        }
        return axis if len(levels) > 1 else None

    def by_dose_group(rows, factor):
        """`(rows, refusal)`: ``rows`` (past `by_cell_type`) keyed by (cell type,
        level) when ``factor`` (`dose_group_factor`) is set, a copy of
        `growth_model._group_by_level`: ``channel`` becomes
        ``<cell type> [<factor>: <level>]``, the cell type kept in
        ``_group_base`` and the level in ``_group_level``; Phase keeps its name.
        A row with no level is the runner's refusal, word for word, with no
        rows."""
        if factor is None or "channel" not in rows.columns or "level" not in rows.columns:
            return rows, None
        blank = [_blank_cell(v) for v in rows["level"].to_list()]
        if any(blank):
            keys = [c for c in ("date", "microscope") if c in rows.columns]
            members = sorted({
                "/".join(str(r[c]) for c in keys if not _blank_cell(r[c]))
                or "(unnamed)"
                for r, b in zip(rows.select(keys).iter_rows(named=True), blank,
                                strict=True) if b
            }) if keys else ["(unnamed)"]
            return rows.head(0), (
                f"{', '.join(members)}: no {factor!r} level on some rows, while the "
                f"study fits one dose-response per {factor!r} level. Re-run "
                "`friendchip aggregate` on experiments that each bind "
                "analysis.factors.group_by."
            )
        bases = [str(c) for c in rows["channel"].to_list()]
        levels = [group_level_text(v) for v in rows["level"].to_list()]
        phase = [b.lower() == "phase" for b in bases]
        return rows.with_columns(
            pl.Series("_group_base", bases, dtype=pl.String),
            pl.Series(
                "_group_level",
                [None if p else lv for p, lv in zip(phase, levels, strict=True)],
                dtype=pl.String,
            ),
            pl.Series("channel", [
                b if p else _LEVEL_GROUP_NAME.format(base=b, factor=factor, level=lv)
                for b, p, lv in zip(bases, phase, levels, strict=True)
            ], dtype=pl.String),
        ), None

    def greulich_input(rows, metric, dose_axis):
        """`(points, left_out)`: the points a Greulich fit sees — per condition,
        cell type and dose, the mean over acquisitions of each acquisition's
        zero-dose-normalised mean — and the acquisitions left out for want of a
        positive dose-0 mean (`divide_by_level0`).

        The dose is the members' `dose` binding, never the grouping level. Empty unless `dose_axis` is a dose — the refusal gate.

        THE GROUP IS THE CELL TYPE, as `growth_model`'s study fit
        (`_group_by_cell_type`), through `by_cell_type`; and within each level
        of a grouping factor other than the dose (`dose_axis["within"]`, a
        medium beside an antibiotic), the (cell type, level), as the runner's
        `_group_by_level`. Empty where it refuses a row with no
        level (`by_dose_group`).
        """
        if rows.is_empty() or metric not in rows.columns or not dose_axis["numeric"]:
            return pl.DataFrame(), pl.DataFrame()
        rows = by_cell_type(rows)
        rows, refused = by_dose_group(rows, dose_axis.get("within"))
        if refused:
            return pl.DataFrame(), pl.DataFrame()
        acquisition = [
            "strain_condition", "experiment_label", "strain", "carbon_source",
            "cm_range", "date", "biological_replicate", "channel",
        ]
        # level-coercion-ok: reached only on a dose (the gate above)
        data = rows.with_columns(
            pl.col(metric).cast(pl.Float64, strict=False),
            pl.col("dose").cast(pl.Float64, strict=False),
        ).drop_nulls([metric, "dose"])
        if data.filter(pl.col("dose") == 0).is_empty():
            return pl.DataFrame(), pl.DataFrame()
        data, left_out = divide_by_level0(
            data, metric, acquisition, pl.col("dose") == 0
        )
        data = data.drop_nulls("_normalised")
        if data.is_empty():
            return pl.DataFrame(), left_out
        # Ordered groups: the fit is sensitive to the last bit of each mean.
        per_acq = data.group_by([*acquisition, "dose"], maintain_order=True).agg(
            pl.col("_normalised").mean().alias("value"),
            pl.col("position").n_unique().alias("n_positions"),
            pl.col("_normalised").std(ddof=1).alias("std"),
        )
        n = pl.col("value").count()
        # Not by strain: a cell type's members may name different strains
        # (one imaged the other way round), and the runner pools them; the
        # strains are listed instead.
        return per_acq.group_by([
            "strain_condition", "experiment_label", "carbon_source",
            "cm_range", "channel", "dose",
        ], maintain_order=True).agg(
            pl.col("strain").unique(maintain_order=True).sort()
            .str.join(" + ").alias("strain"),
            pl.col("value").mean().alias("value"),
            pl.col("biological_replicate").n_unique().alias("n_biological_replicates"),
            pl.col("n_positions").sum().alias("n_positions"),
            n.alias("n_acquisitions"),
            pl.when(n > 1).then(pl.col("value").std(ddof=1) / n.sqrt())
            .otherwise(None).alias("sem"),
        ), left_out

    def ic50_start(x, y):
        """Where to start the IC50 search: the dose at which y crosses 0.5."""
        x = np.asarray(x, dtype=float)
        y = np.asarray(y, dtype=float)
        ok = np.isfinite(x) & np.isfinite(y)
        x, y = x[ok], y[ok]
        if x.size == 0:
            return 1.0
        top = float(x.max())
        fallback = top / 2 if top > 0 else 1.0
        order = np.argsort(x)
        x, y = x[order], y[order]
        d = y - 0.5
        for i in range(x.size - 1):
            if not (np.isfinite(d[i]) and np.isfinite(d[i + 1])):
                continue
            if d[i] == 0:
                return float(x[i]) if x[i] > 0 else fallback
            if d[i] * d[i + 1] < 0 and x[i + 1] != x[i]:
                at = x[i] + (0.5 - y[i]) / (y[i + 1] - y[i]) * (x[i + 1] - x[i])
                return float(at) if at > 0 else fallback
        nearest = float(x[int(np.argmin(np.abs(d)))])
        return nearest if nearest > 0 else fallback

    _RESULT_COLUMNS = (
        "experiment", "channel", "strain", "half_inhibition_dose",
        "half_inhibition_dose_extrapolated", "IC50", "IC50_se", "lambda0_star",
        "lambda0_star_se", "R2", "RMSE", "n_points", "status",
    )

    def fit_sigma(x, sem):
        """The per-point sigma for `curve_fit`, or None for an unweighted fit —
        `growth_model._fit_sigma`'s rule, held to it by `GreulichParityTests`.

        Each replicate normalises to its OWN level-0 mean, so on two or more
        replicates the anchor is 1.0 with SEM 0. Requiring EVERY SEM to be
        usable dropped the weights of every dose on every multi-replicate study. The anchor's residual is zero, so it takes the smallest
        dosed SEM, which is inert; a dosed point without a usable SEM still
        makes the fit unweighted.
        """
        x = np.asarray(x, dtype=float)
        sem = np.asarray(sem, dtype=float).copy()
        usable = np.isfinite(sem) & (sem > 1e-12)
        anchor = x == 0.0
        dosed = ~anchor
        if not dosed.any() or not usable[dosed].all():
            return None
        sem[anchor & ~usable] = float(np.min(sem[dosed]))
        return sem

    #: The lack-of-fit refusal and its level — `growth_model.FIT_STATUS_LACK_OF_FIT`
    #: and `LACK_OF_FIT_ALPHA`.
    _FIT_STATUS_LACK_OF_FIT = "refused: lack of fit"
    _LACK_OF_FIT_ALPHA = 0.05

    def greulich_ci_df(x, n_sem, sem, weighted):
        """The t / F degrees of freedom behind the SEMs — `growth_model._greulich_ci_df`,
        held to it by `GreulichParityTests`.

        Weighted: the smallest count of units behind a dosed SEM, minus one (the
        level-0 count too where its own SEM is measured, since its spread is
        folded into every dosed SEM). Unweighted: dosed points minus two. Never
        below 1.
        """
        x = np.asarray(x, dtype=float)
        if not weighted:
            return max(int(np.count_nonzero(x != 0.0)) - 2, 1)
        n = np.asarray(n_sem, dtype=float)
        sem = np.asarray(sem, dtype=float)
        anchor = x == 0.0
        counts = n[~anchor].tolist()
        anchor_measured = anchor & np.isfinite(sem) & (sem > 1e-12)
        counts += n[anchor_measured].tolist()
        finite = [c for c in counts if np.isfinite(c)]
        if not finite:
            return 1
        return max(int(min(finite)) - 1, 1)

    def lack_of_fit(x, y, fitted, sigma, df):
        """`(F, residual_df, p, refusal)` — `growth_model._lack_of_fit`, held to
        it by `GreulichParityTests`.

        chi2 over the DOSED points (the level-0 residual is zero by
        construction) per residual df, against F(n_dosed − 2, df). A weighted
        fit whose p is below the level is refused: the curve misses the points
        by more than their SEMs allow. An unweighted fit is not tested — its
        residuals are the only estimate of the spread.
        """
        from scipy.stats import f as f_dist

        nan = float("nan")
        if sigma is None:
            return nan, nan, nan, None
        x = np.asarray(x, dtype=float)
        dosed = x != 0.0
        nu1 = int(np.count_nonzero(dosed)) - 2
        if nu1 < 1 or df < 1:
            return nan, nan, nan, None
        z = (np.asarray(y, dtype=float) - np.asarray(fitted, dtype=float)) / np.asarray(
            sigma, dtype=float
        )
        chi2 = float(np.sum(z[dosed] ** 2))
        if not np.isfinite(chi2):
            return nan, float(nu1), nan, None
        stat = chi2 / nu1
        p = float(f_dist.sf(stat, nu1, df))
        reason = None
        if p < _LACK_OF_FIT_ALPHA:
            reason = (
                f"{_FIT_STATUS_LACK_OF_FIT} (chi2/df = {stat:.3g}, "
                f"F({nu1}, {df}) p = {p:.2g} < {_LACK_OF_FIT_ALPHA:g}): the curve misses "
                "the points by more than their SEMs allow"
            )
        return stat, float(nu1), p, reason

    def covariance_rule(x, sigma):
        """`(absolute_sigma, pcov_factor)` for the fit — `growth_model._covariance_rule`,
        held to it by `GreulichParityTests`.

        With SEMs they are KNOWN: `absolute_sigma=True`, so the IC50 SE (and
        the `unconstrained` verdict read from it) is the runner's. Without
        SEMs the residuals scale the covariance, divided by the DOSED points
        minus two: the anchor is 1.0 by construction with a zero residual.
        """
        if sigma is not None:
            return True, 1.0
        x = np.asarray(x, dtype=float)
        n_dosed = int(np.count_nonzero(x != 0.0))
        return False, (x.size - 2) / max(n_dosed - 2, 1)

    def fit_dose_response(table):
        """`(results, curve)`: one verdict row per channel, and the fitted curve
        of each channel whose fit is usable."""
        if table.is_empty():
            return pl.DataFrame(schema={c: pl.String for c in _RESULT_COLUMNS}), pl.DataFrame()
        results = []
        curve = []
        for channel in sorted(table["channel"].drop_nulls().unique().to_list()):
            pts = (
                table.filter(pl.col("channel") == channel)
                .drop_nulls(["dose", "value"])
                .sort("dose")
            )
            first = pts.row(0, named=True) if pts.height else {}
            row = {
                "experiment": first.get("experiment_label") or "",
                "channel": channel,
                "strain": first.get("strain") or "",
                "half_inhibition_dose": float("nan"),
                "half_inhibition_dose_extrapolated": None,
                "IC50": float("nan"),
                "IC50_se": float("nan"),
                "lambda0_star": float("nan"),
                "lambda0_star_se": float("nan"),
                "R2": float("nan"),
                "RMSE": float("nan"),
                "n_points": pts["dose"].n_unique(),
            }
            results.append(row)
            if str(channel).lower() == "phase":
                row["status"] = "skipped: phase channel"
                continue
            if row["n_points"] < 4:
                row["status"] = "skipped: fewer than 4 concentrations"
                continue
            # level-coercion-ok: the table is empty unless the dose is a dose
            x = pts["dose"].to_numpy().astype(float)
            y = pts["value"].to_numpy().astype(float)
            sem = pts["sem"].to_numpy().astype(float)
            sigma = fit_sigma(x, sem)
            df_sem = greulich_ci_df(
                x, pts["n_acquisitions"].to_numpy().astype(float), sem,
                sigma is not None,
            )
            monotone, why = check_monotonic(x, y)
            if not monotone:
                row["status"] = f"skipped: non-monotone dose-response ({why})"
                continue
            try:
                top = float(np.max(x))
                upper = max(0.02, 5 * top)
                start = float(np.clip(ic50_start(x, y), 0.0101, 0.999 * upper))
                absolute, pcov_factor = covariance_rule(x, sigma)
                popt, pcov = curve_fit(
                    greulich_z, x, y, p0=[start, 1.0], sigma=sigma,
                    absolute_sigma=absolute,
                    bounds=([0.01, 0.2], [upper, 3.0]), max_nfev=20_000,
                )
                pcov = pcov * pcov_factor
                resid = y - greulich_z(x, *popt)
                ss_res = float(np.sum(resid**2))
                ss_tot = float(np.sum((y - np.mean(y)) ** 2))
                r2 = 1.0 - ss_res / ss_tot if ss_tot != 0 else float("nan")
                se = np.sqrt(np.diag(pcov))
                _lof = lack_of_fit(x, y, greulich_z(x, *popt), sigma, df_sem)
                # The runner's search range for the half dose: 10× the top dose.
                half = _half_inhibition_dose(popt[0], popt[1], 10 * top)
                status, usable = fit_status(
                    r2, popt[0], se[0], top, _lof[3],
                    rho=popt[1], ic50_ceiling=upper, half=half,
                )
                fitted = {
                    "IC50": float(popt[0]), "IC50_se": float(se[0]),
                    "half_inhibition_dose": half,
                    "half_inhibition_dose_extrapolated": half_dose_extrapolated(
                        half, top
                    ),
                    "lambda0_star": float(popt[1]), "lambda0_star_se": float(se[1]),
                    "R2": r2, "RMSE": float(np.sqrt(np.mean(resid**2))),
                }
                grid = np.linspace(0.0, 1.05 * top, 160)
                drawn = greulich_z(grid, *popt) if usable else []
            except Exception as exc:  # noqa: BLE001 - besteffort
                row["status"] = f"fit failed: {exc}"
                continue
            row.update(fitted, status=status)
            curve.extend(
                {"experiment": row["experiment"], "channel": channel,
                 "strain": row["strain"], "dose": float(c), "value": float(z)}
                for c, z in zip(grid[: len(drawn)], drawn, strict=True)
            )
        # Laid out by `_RESULT_COLUMNS`, potency first: the table
        # shows the half dose before the concentration scale IC50*.
        frame = (
            pl.DataFrame(results).select(_RESULT_COLUMNS) if results
            else pl.DataFrame(schema={c: pl.String for c in _RESULT_COLUMNS})
        )
        return frame, (pl.DataFrame(curve) if curve else pl.DataFrame())

    return (
        by_cell_type,
        by_dose_group,
        cell_type_colours,
        cell_type_name,
        cell_type_table,
        dose_group_factor,
        fit_dose_response,
        follow_recorded_colours,
        greulich_input,
        group_level_text,
        study_preset,
    )



@app.cell(hide_code=True)
def _(Path, hashlib, json):
    import datetime as _dt

    # ── What this aggregate was built from, and whether that still holds ─────
    #
    # Re-derives each member's two hashes from `_study_manifest.json` and names a
    # changed or vanished one STALE, as `study status` does. Registry membership is NOT
    # checked, so it says "recorded members unchanged", never CURRENT. A template cannot
    # import FriendChip: these are COPIES of `study._sha256_files` / `AGGREGATE_INPUTS`
    # and `growth_database._params_sha256` / `_PARAMS_SECTIONS` / `_PARAMS_PATHS`, held
    # by a parity test. This file's entry is its BASENAME.
    _STUDY_MANIFEST_NAME = "_study_manifest.json"
    _ANALYSIS_DIR = "Growth_rates_analysis"
    _MEMBER_CONFIG_NAME = "friendchip_config.json"
    #: `io.splits.ROOT_SPLIT_LABEL` and `ROOT_SPLIT_TOKEN`: a split selection
    #: naming the unsplit run.
    _ROOT_SPLIT_NAMES = ("Root (no splits)", "__root__")
    #: One line on purpose: `cm_concentrations.csv` is a FILE the aggregate
    #: hashes, not a level column (`FactorAxisTests` allows exactly this line).
    _AGGREGATE_INPUTS = ("whole_chamber/growth_data.csv", "factors.csv", "factors.json", "cm_concentrations.csv")  # scope-door-exempt: a copy of study.AGGREGATE_INPUTS
    _PARAMS_SECTIONS = (
        "growth_analysis",
        "growth_time_analysis",
        "growth_radius_analysis",
        "growth_depth_analysis",
        "chamber",
        "growth_significance",
        "single_cell_analysis",
        "interaction_model",
        "lineage_selection",
    )
    _PARAMS_PATHS = (
        "splits.split_ranges",
        "analysis.factors.group_by",
        "analysis.factors.dose",
    )

    def _member_config(exp_dir):
        """`study._load_config_quiet`: the raw file, `{}` when absent or unreadable."""
        cfg_path = Path(exp_dir) / _MEMBER_CONFIG_NAME
        if not cfg_path.is_file():
            return {}
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _tiff_root_of(exp_dir):
        """A copy of `_helpers.member_tiff_root`: the member's
        `paths.tiff_directory`, relative to the experiment or absolute."""
        _paths = _member_config(exp_dir).get("paths")
        _raw = (_paths.get("tiff_directory") if isinstance(_paths, dict) else None) \
            or "Tiff"  # tiff-root-exempt: a template copy of the door
        _p = Path(str(_raw)).expanduser()
        return _p if _p.is_absolute() else Path(exp_dir) / _p

    def _split_token(name):
        """A copy of `io.splits.sanitize_split_label`: the folder a split's
        analysis output goes to, or None."""
        import re

        text = str(name).strip().lower()
        if not text or not re.search(r"[a-z0-9]", text):
            return None
        parts = re.split(r"[^a-z0-9+-]+", text)
        while parts and not parts[0]:
            parts.pop(0)
        while parts and not parts[-1]:
            parts.pop()
        return "-".join(parts) or None

    def _time_course_files(root):
        """A copy of `_helpers.growth_time_files`: the whole
        chamber's `all_positions_*.csv` of the splits the member declares
        (`splits.split_ranges` entries with a two-number range, as
        `_resolve_split_ranges` reads them, plus
        `growth_time_analysis.selected_splits`), by folder name. With splits
        declared, the unsplit run's flat files are left out, even when the
        selection names the root; with none, every folder is read,
        unless the config says there are no splits and flat files stand beside
        them: the splits were removed (`splits_were_removed`)."""
        _ta = root / "whole_chamber" / "time_analysis"  # scope-door-exempt: a copy of _helpers.growth_time_files
        if not _ta.is_dir():
            return []
        cfg = _member_config(root.parent)
        _splits = cfg.get("splits")
        _ranges = _splits.get("split_ranges", []) if isinstance(_splits, dict) else []
        declared = set()
        for _e in _ranges if isinstance(_ranges, list) else ():
            if not isinstance(_e, dict):
                continue
            _rng = _e.get("range")
            if not (isinstance(_rng, list) and len(_rng) == 2):
                continue
            try:
                int(_rng[0]), int(_rng[1])
            except (TypeError, ValueError):
                continue
            _tok = _split_token(_e.get("name", "split"))
            if _tok:
                declared.add(_tok)
        _section = cfg.get("growth_time_analysis")
        _sel = _section.get("selected_splits") if isinstance(_section, dict) else None
        # `io.names.name_list`, as `normalize_selected_splits` reads a list.
        selection = [
            t for t in (str(x).strip() for x in _sel if x is not None) if t
        ] if isinstance(_sel, (list, tuple)) else []
        kept = declared | {
            t for t in (_split_token(x) for x in selection if x not in _ROOT_SPLIT_NAMES)
            if t
        }
        out = []
        if not declared:
            out += sorted(_ta.glob("all_positions_*.csv"))
        _any_selected = any(
            _split_token(x) for s in cfg.values() if isinstance(s, dict)
            and isinstance(s.get("selected_splits"), (list, tuple))
            for x in s["selected_splits"]
            if x is not None and str(x).strip() not in _ROOT_SPLIT_NAMES)
        if out and isinstance(_splits, dict) and not _any_selected and (
                _splits.get("split_ranges") == []):
            return out
        for _sub in sorted(q for q in _ta.iterdir() if q.is_dir()):
            if declared and _split_token(_sub.name) not in kept:
                continue
            out += sorted(_sub.glob("all_positions_*.csv"))
        return out

    def _aggregate_files(analysis_root):
        """A copy of `study.aggregate_input_files`: the inputs, the scope record,
        the data_quality verdict (as `io.scopes.data_quality_verdict`: the scoped
        directory only, never a pre-scope root one) and each interface
        scope's table (read off the record, as `scopes_available`)."""
        root = Path(analysis_root)
        files = [root / n for n in _AGGREGATE_INPUTS]
        record = root / "growth_scopes.json"
        files.append(record)
        _dq_dir = root / "whole_chamber" / "data_quality"  # scope-door-exempt: a copy of io.scopes.data_quality_verdict
        files.append(_dq_dir / "data_quality_verdict.json")
        try:
            written = json.loads(record.read_text(encoding="utf-8")).get("scopes_written") or []
        except (OSError, ValueError, AttributeError):
            written = []
        for s in written:
            s = str(s)
            # Both interface families (`interface_<R>um`, `interface_both_<R>um`).
            if s.startswith("interface_") and s.endswith("um"):  # scope-door-exempt: a copy of io.scopes.is_interface_scope
                files.append(root / s / "growth_data.csv")
        # The time course beside the CSV: a copy of
        # `_helpers.growth_time_files` for the whole chamber, and the clock.
        files += _time_course_files(root)
        files.append(_tiff_root_of(root.parent) / "_frame_times.json")
        return files

    def _aggregate_content_sha256(analysis_root):
        """`study.aggregate_fingerprint`'s content half: name + bytes, path order."""
        h = hashlib.sha256()
        for f in sorted(_aggregate_files(analysis_root)):
            try:
                h.update(str(f.name).encode())
                h.update(f.read_bytes())
            except OSError:
                continue
        return h.hexdigest()

    def _re_tracked(exp_dir):
        """Whether a lineage table was rebuilt since the member's growth tables or
        its time course were made: a copy of `_helpers.pooled_table_refusal` and
        `current_time_files`. A record that names no table, and a
        table not on disk, say nothing."""
        _exp = Path(exp_dir)
        root = _exp / _ANALYSIS_DIR
        records = [root / "growth_scopes.json"]
        records += sorted({p.parent / "_job.json" for p in _time_course_files(root)})
        for record in records:
            try:
                tables = json.loads(record.read_text(encoding="utf-8")).get("lineage_tables")
            except (OSError, ValueError, AttributeError):
                continue
            for rel, recorded in (tables.items() if isinstance(tables, dict) else ()):
                try:
                    _st = (_exp / rel).stat()
                except OSError:
                    continue
                # `resume.fingerprint_inputs` of one file, mtime on its 100 ns grid.
                _id = f"{Path(rel).name}|{_st.st_size}|{_st.st_mtime_ns // 100 * 100}"
                if "sha256:" + hashlib.sha256(_id.encode()).hexdigest() != recorded:
                    return True
        return False

    def _config_value_at(config, dotted):
        node = config
        for key in dotted.split("."):
            if not isinstance(node, dict):
                return None
            node = node.get(key)
        return node

    def _params_sha256(config):
        """`growth_database._params_sha256`: the analysis-relevant config subset."""
        # `growth_database._PARAMS_UNSET_WHEN_EMPTY`: an empty selected_splits is the
        # key being absent, so a default back-fill does not change the digest.
        unset = {
            "growth_analysis": "selected_splits",
            "growth_radius_analysis": "selected_splits",
        }
        subset = {
            k: (
                {
                    kk: vv for kk, vv in config[k].items()
                    if not (kk == unset.get(k) and vv in (None, []))
                }
                if isinstance(config[k], dict) else config[k]
            )
            for k in _PARAMS_SECTIONS if k in config
        }
        consumed = {
            dotted: _config_value_at(config, dotted)
            for dotted in _PARAMS_PATHS
            if _config_value_at(config, dotted) is not None
        }
        if consumed:
            subset["_consumed"] = consumed
        blob = json.dumps(subset, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def read_study_manifest(csv_path):
        """This aggregate's provenance, checked against disk. Never raises.

        ``state`` is one of ``absent`` (no CSV), ``unregistered`` (no manifest,
        no entry for this file, or an entry for a file written elsewhere),
        ``stale`` (a recorded member's content or parameters changed, it was
        re-tracked since its analysis, or it is no longer analysed) or ``unchanged`` (every recorded member re-hashed
        equal — registry membership is NOT checked here; see the cell comment).
        """
        out = {
            "state": "absent", "reason": "", "written": "",
            "written_source": "manifest", "n_members": 0,
            "microscopes": {}, "members": [],
        }
        if csv_path is None or not Path(csv_path).is_file():
            return out
        csv_path = Path(csv_path).resolve()
        sdir = csv_path.parent
        out["state"] = "unregistered"
        manifest_file = sdir / _STUDY_MANIFEST_NAME
        if not manifest_file.is_file():
            out["reason"] = f"no `{_STUDY_MANIFEST_NAME}` beside it"
            return out
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            out["reason"] = f"`{_STUDY_MANIFEST_NAME}` is unreadable ({exc})"
            return out
        outputs = manifest.get("outputs") if isinstance(manifest, dict) else None
        entry = (outputs or {}).get(csv_path.name) if isinstance(outputs, dict) else None
        if not isinstance(entry, dict):
            out["reason"] = f"the manifest records no build of `{csv_path.name}`"
            return out
        out["written"] = str(entry.get("written") or "")
        if not out["written"]:
            # Every build since studies got their manifest records
            # `written`; a hand-edited entry
            # may not, and then the manifest's own mtime is the best bound.
            try:
                out["written"] = _dt.datetime.fromtimestamp(
                    manifest_file.stat().st_mtime, tz=_dt.UTC
                ).isoformat()
                out["written_source"] = "manifest mtime"
            except OSError:
                pass
        if entry.get("path"):
            recorded = Path(str(entry["path"]))
            recorded = recorded if recorded.is_absolute() else sdir / recorded
            if recorded.resolve() != csv_path:
                out["reason"] = (
                    f"the recorded build was written to `{recorded}`, not this file"
                )
                return out
        members = entry.get("members") or {}
        if not isinstance(members, dict):
            members = {}
        out["n_members"] = len(members)
        rows = []
        for exp_dir, rec in sorted(members.items()):
            rec = rec if isinstance(rec, dict) else {}
            scope = str(rec.get("microscope") or "")
            out["microscopes"][scope] = out["microscopes"].get(scope, 0) + 1
            root = Path(exp_dir) / _ANALYSIS_DIR
            # Analysed = the whole chamber's table, as `study.study_members`; a
            # pre-scope root table is never read.
            if not (root / _AGGREGATE_INPUTS[0]).is_file():
                state = "no longer analysed"
            elif _aggregate_content_sha256(root) != rec.get("content_sha256"):
                state = "content changed"
            elif _re_tracked(exp_dir):
                state = "re-tracked, not re-analysed"
            elif _params_sha256(_member_config(exp_dir)) != rec.get("params_sha256"):
                state = "parameters changed"
            else:
                state = "unchanged"
            rows.append({
                "date": str(rec.get("date") or Path(exp_dir).name),
                "microscope": scope,
                "state": state,
                "experiment_dir": str(exp_dir),
            })
        out["members"] = rows
        out["state"] = (
            "stale" if any(r["state"] != "unchanged" for r in rows) else "unchanged"
        )
        return out

    return (read_study_manifest,)


@app.cell(hide_code=True)
def _(mo):
    _args = mo.cli_args()
    # `growth_aggregate` installs this template INTO the study root it just wrote
    # `unified_growth_data.csv` to, so the notebook's own location IS that root. The default is
    # the RELATIVE "." — resolved against `mo.notebook_dir()` below — so the same notebook file
    # works unchanged on every machine that mounts the study, rather than baking one host's
    # absolute view of the share into what the user sees. An explicit --base-dir still wins.
    _default_base = _args.get("base-dir", "") or "."

    base_dir_title = "Study root directory"
    study_root_input = mo.ui.text(
        value=_default_base,
        label="",
        placeholder=". (the notebook's own directory) or ../another_study",
        full_width=True,
    )
    #: The growth metrics — the same choice, in the same words, as the other two
    #: explorers (`GrowthMetricOptionsTests`). The two REPORTED trajectories come
    #: first and stay the default; the rest are checks
    #: beside them. All six are offered whatever the table
    #: holds — the options cannot be read off the file this cell's own path input
    #: points at — and a metric the aggregate lacks is SAID by the panels, never
    #: swapped for another.
    _GROWTH_METRICS = {
        # The signed rate first: the headline and the default.
        "all windows, signed (growth_rate_all_windows)": "growth_rate_all_windows",
        "positive only (growth_rate)": "growth_rate",
        "positive only, biomass-weighted "
        "(growth_rate_biomass_weighted_positive_only)":
            "growth_rate_biomass_weighted_positive_only",
        "all windows, signed, biomass-weighted "
        "(growth_rate_biomass_weighted_all_windows)":
            "growth_rate_biomass_weighted_all_windows",
        "all windows, biomass-weighted, whole channel, unfiltered "
        "(growth_rate_biomass_weighted_whole_channel)":
            "growth_rate_biomass_weighted_whole_channel",
        "cell number, d ln N/dt, no division calls "
        "(growth_rate_cell_number_all_windows)":
            "growth_rate_cell_number_all_windows",
    }
    metric_title = "Growth metric"
    metric_dropdown = mo.ui.dropdown(
        options=_GROWTH_METRICS,
        value="all windows, signed (growth_rate_all_windows)",
        label="",
    )
    # Not disabled on a categorical axis: the axis is resolved from the file the
    # `study_root_input` in THIS cell points at, so reading it here would make the
    # cell depend on its own output. It is a no-op instead, with a note by the
    # chart saying so.
    normalise_checkbox = mo.ui.checkbox(
        value=False,
        label="Normalize to matched zero-dose condition (numeric dose only)",
    )
    points_checkbox = mo.ui.checkbox(
        value=True,
        label="Show individual position points",
    )
    # Displayed in the sidebar (below), not here.
    return (
        study_root_input,
        base_dir_title,
        metric_dropdown,
        metric_title,
        normalise_checkbox,
        points_checkbox,
    )


@app.cell(hide_code=True)
def _(
    CM_AXIS, Path, alt, follow_recorded_colours, study_root_input, read_aggregate, mo,
    pl,
):
    _base = study_root_input.value.strip()
    _load_error = ""
    recorded_colours_note = ""
    # The legacy default, only until `resolve_axis` reads the members' own
    # `factors.json`. Kept EQUAL to `CM_AXIS`: a second literal of
    # the same axis is how the unit came to disagree with itself in one file.
    axis = dict(CM_AXIS)
    if not _base:
        growth_all = pl.DataFrame()
        csv_path = None
    else:
        # Relative input (the default ".") resolves against the notebook's own directory, not
        # the process working directory — marimo does not chdir, so cwd is wherever the user
        # launched from. Absolute values are honoured as-is.
        _p = Path(_base).expanduser()
        if not _p.is_absolute():
            _nbdir = mo.notebook_dir()
            _p = (_nbdir / _p) if _nbdir is not None else _p
        csv_path = _p.resolve() / "unified_growth_data.csv"
        if not csv_path.exists():
            growth_all = pl.DataFrame()
            _load_error = f"`unified_growth_data.csv` not found in `{_base}`. Run `friendchip aggregate` first."
        else:
            try:
                growth_all, axis = read_aggregate(csv_path)
                growth_all, recorded_colours_note = follow_recorded_colours(growth_all)
            except Exception as _exc:  # noqa: BLE001 - besteffort
                growth_all = pl.DataFrame()
                _load_error = str(_exc)

    AXIS_LABEL = axis["label"]
    AXIS_SHORT = axis["short"]
    AXIS_NUMERIC = axis["numeric"]
    _LEVEL_FIELD = "level:Q" if AXIS_NUMERIC else "level:N"
    _LEVEL_SORT = None if AXIS_NUMERIC else (
        [str(v) for v in axis["levels"]] or "ascending"
    )
    #: Tick styling for a CATEGORICAL level — see explore.py for the rationale.
    #: Long level names (a strain pairing is ~44 chars) otherwise rotate to 90°,
    #: and at five levels they collide and truncate away the *distinguishing*
    #: part. `split` wraps on the pack separator " + " (`factors.PACK_SEP`):
    #: space-plus-space, never a bare "+", which is legitimate inside a medium
    #: name. A level with no " + " is returned unchanged.
    _LEVEL_AXIS = {
        "labelAngle": -30,
        "labelLimit": 400,
        "labelExpr": "split(datum.label, ' + ')",
    }

    def level_x(title=None, **kwargs):
        """The x encoding for the grouping level — the ONLY way to build one.

        A categorical level encoded `:Q` is the coercion that empties the plot;
        it must be `:N`, sorted by the factor's declared level order. **Every
        layer sharing an x scale must come from here**: a layered chart merges
        its layers' x scales, so one sibling built as a bare `alt.X("level:N")`
        drops the sort and reverts the whole chart to alphabetical. Nothing else
        may name the field, which is why `_LEVEL_FIELD`/`_LEVEL_SORT` are private.
        """
        if AXIS_NUMERIC:
            return alt.X(_LEVEL_FIELD, title=title or AXIS_LABEL, **kwargs)
        kwargs.setdefault("axis", alt.Axis(**_LEVEL_AXIS))
        return alt.X(
            _LEVEL_FIELD, title=title or AXIS_LABEL, sort=_LEVEL_SORT, **kwargs
        )

    _blocks = []
    if _load_error:
        _blocks.append(mo.callout(mo.md(_load_error), kind="warn"))
    if not growth_all.is_empty():
        _blocks.append(mo.md(
            f"**Grouping axis:** `{axis['name']}` — "
            f"{'numeric' if AXIS_NUMERIC else 'categorical'}."
        ))
    for _w in axis.get("warnings") or []:
        _blocks.append(mo.callout(mo.md(_w), kind="warn"))
    axis_note = mo.vstack(_blocks) if _blocks else mo.md("")
    return (
        AXIS_LABEL,
        AXIS_NUMERIC,
        AXIS_SHORT,
        axis,
        axis_note,
        csv_path,
        growth_all,
        level_x,
        recorded_colours_note,
    )



@app.cell(hide_code=True)
def _(growth_all, mo):
    #: THE SCOPE — which cells the rows describe: the whole
    #: chamber, or each `interface_<R>um` the members' growth_analysis wrote.
    #: The aggregate carries every scope under `scope`; they are NEVER pooled,
    #: like splits — every view below reads one scope's rows. An aggregate
    #: written before has no column and is the whole chamber.
    _scopes = (
        sorted(
            {str(s) for s in growth_all["scope"].drop_nulls().unique().to_list()},
            key=lambda s: (s != "whole_chamber", s),  # scope-door-exempt: template copy
        )
        if "scope" in growth_all.columns else []
    ) or ["whole_chamber"]  # scope-door-exempt: template copy
    #: A copy of io.scopes.parse_scope: `interface_<R>um` = auxotroph at the
    #: interface beside the WHOLE-CHAMBER prototroph (the default);
    #: `interface_both_<R>um` = both strains at the interface.
    _labels = {}
    for _s in _scopes:
        _both = _s.startswith("interface_both_")  # scope-door-exempt: template copy
        _rest = _s.removeprefix("interface_both_" if _both else "interface_")  # scope-door-exempt: template copy
        if _rest != _s and _rest.endswith("um"):
            _r = _rest.removesuffix("um").replace("p", ".")
            _labels[
                f"interface {_r} µm, both strains"
                if _both else
                f"interface {_r} µm"
            ] = _s
        else:
            _labels["whole chamber (every cell)"] = _s
    scope_title = f"Analysis scope ({len(_labels)} available)"
    scope_select = mo.ui.dropdown(
        options=_labels, value=next(iter(_labels)), label="",
    )
    return scope_select, scope_title


# ─── The sparse-channel gate ─────────────────────────────────────────────────
@app.cell(hide_code=True)
def _(position_name, position_number):
    #: COPIED from `friendchip.runners._helpers.factors` (a template cannot import
    #: FriendChip): `MIN_CELLS_PER_FRAME` and `drop_sparse_channels`, which every
    #: runner passes a growth table through before a LEVEL statistic. Without
    #: it this notebook would average rows the runners drop: one chamber holding
    #: two cells per frame can move a whole level's mean on its own.
    #: `SparseGateParityTests`
    #: executes this copy against production; change both or neither.
    MIN_CELLS_PER_FRAME = 20.0
    _SPARSE_CHANNEL_COLUMN = "cells_per_frame_median"

    def sparse_channel_gate(
        rows, columns, min_cells, excluded=None, roles=None, dose_splits=None
    ):
        """`drop_sparse_channels` over plain rows:
        `(keep, dropped, reason, applied, declared, coupled)`.

        `rows` are dicts, one per table row; `columns` are the TABLE's columns,
        because an absent count column is "the gate could not run", never "no
        chamber is sparse". `keep` holds one bool per row.

        A position the user DECLARED excluded leaves first, whole,
        named once in `declared` with its reason — never also as sparse.
        `excluded` is `{position number: reason}` from the experiment's own
        config, or None to read each row's `declared_excluded` /
        `declared_exclusion_reason` (an aggregate, the warehouse).

        THE COUPLED GATE: inside a dose
        split, a prototroph + auxotroph position whose either channel is below
        the gate leaves for BOTH; `coupled` names the rows left only because the
        PARTNER is below it, never also as sparse. `roles` is
        `{position: {channel: role}}` from the experiment's identity record, or
        None to read each row's `identity_role`; `dose_splits` the split tokens
        the dose applies in (sanitised), or None to read each row's `dose_split`.
        Neither declared = unknown = no coupling.

        Three rules the obvious count gate gets wrong: `min_cells <= 0` is the
        gate OFF; an absent column is reported (`applied=False` with a reason);
        a missing count is KEPT — unmeasured is not empty.
        """
        import re as _re

        def _number(v):
            # 2, 2.0 and "Pos02" alike; a float that is not whole matches nothing.
            if v is None or isinstance(v, bool):
                return None
            if not isinstance(v, (int, float)):
                try:
                    v = float(str(v).strip())
                except ValueError:
                    return position_number(v)
            return int(v) if v == v and float(v) == int(v) else None

        def _cell(v):
            # One cell, as the runners' labels read it: a number as itself, a
            # name through the one parser (a chamber's `Pos04-02` is 10402).
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return int(v) if v == v else None
            return position_number(v)

        def _flagged(v):
            if v is None or v != v:
                return False
            if isinstance(v, str):
                return v.strip().lower() in ("true", "1", "yes")
            return bool(v)

        def _label(row, keys):
            parts = []
            for col in keys:
                if col not in columns:
                    continue
                v = row.get(col)
                if v is None or v != v or (isinstance(v, str) and not v.strip()):
                    continue
                if col == "position":
                    _n = _cell(v)
                    parts.append(position_name(_n) if _n is not None else str(v))
                else:
                    parts.append(str(v))
            return "/".join(parts) if parts else "(unnamed row)"

        def _token(v):
            # `sanitize_split_label`: lower-case, runs of anything but letters,
            # digits and signs become one "-", none at the ends.
            if v is None or v != v:
                return ""
            text = str(v).strip().lower()
            if not _re.search(r"[a-z0-9]", text):
                return ""
            parts = _re.split(r"[^a-z0-9+-]+", text)
            while parts and not parts[0]:
                parts.pop(0)
            while parts and not parts[-1]:
                parts.pop()
            return "-".join(parts)

        def _partners(cells):
            # `coupled_partners`: exactly one prototroph and at least one
            # auxotroph, by the sheet's role, never the fluorophore.
            protos = [c for c, r in cells.items() if r == "prototroph"]
            auxos = [c for c, r in cells.items() if r == "auxotroph"]
            return set(protos + auxos) if len(protos) == 1 and auxos else set()

        _pos_col = "position_numeric" if "position_numeric" in columns else "position"

        def _coupled(rest, floor):
            if roles is None and "identity_role" not in columns:
                return {}
            _ds = None if dose_splits is None else set(dose_splits)
            groups = {}
            for i in rest:
                r = rows[i]
                pos = _number(r.get(_pos_col))
                if pos is None:
                    continue
                try:
                    n = float(r.get(_SPARSE_CHANNEL_COLUMN))
                except (TypeError, ValueError):
                    n = float("nan")
                split = _token(r.get("split_label")) if "split_label" in columns else ""
                gkey = (pos, split) + tuple(
                    str(r.get(e)) for e in ("date", "microscope", "scope") if e in columns
                )
                dose = (
                    _flagged(r.get("dose_split")) if "dose_split" in columns
                    else False
                ) if _ds is None else (split in _ds or (split == "" and bool(_ds)))
                role = (
                    "" if roles is not None
                    else ("" if r.get("identity_role") is None
                          or r.get("identity_role") != r.get("identity_role")
                          else str(r.get("identity_role")))
                )
                cell = groups.setdefault(gkey, {}).setdefault(
                    str(r.get("channel")),
                    {"n": float("nan"), "dose": False, "role": role, "rows": []},
                )
                if n == n and (cell["n"] != cell["n"] or n < cell["n"]):
                    cell["n"] = n
                cell["dose"] = cell["dose"] or dose
                cell["rows"].append(i)
            hit = {}
            for gkey, chans in groups.items():
                cells = (
                    {c: v["role"] for c, v in chans.items()} if roles is None
                    else (roles.get(gkey[0]) or {})
                )
                members = _partners(cells) & set(chans)
                if len(members) < 2 or not any(v["dose"] for v in chans.values()):
                    continue
                low = sorted(
                    c for c in members
                    if chans[c]["n"] == chans[c]["n"] and chans[c]["n"] < floor
                )
                if not low:
                    continue
                for c in sorted(members):
                    if c not in low:
                        hit[(gkey, c)] = (
                            f"partner {low[0]}: {chans[low[0]]['n']:.0f} cells/frame"
                        )
            return {
                (gkey, c): (why, chans[c]["rows"])
                for (gkey, c), why in hit.items()
                for chans in [groups[gkey]]
            }

        n = len(rows)
        if n == 0:
            return [], [], "", False, (), ()
        if excluded is None:
            declared_rows = [
                "declared_excluded" in columns and _flagged(r.get("declared_excluded"))
                for r in rows
            ]
        else:
            declared_rows = [
                bool(excluded) and _pos_col in columns
                and _number(r.get(_pos_col)) in excluded
                for r in rows
            ]
        _why = {}
        for r, out in zip(rows, declared_rows):
            if not out:
                continue
            if excluded is not None:
                _p = _cell(r.get("position", ""))
                reason = excluded.get(_p, "") if _p is not None else ""
            else:
                reason = r.get("declared_exclusion_reason", "")
                reason = "" if reason is None or reason != reason else str(reason)
            _why[_label(r, ("date", "microscope", "position"))] = (
                reason or "no reason recorded"
            )
        declared = tuple(f"{w} (declared: {y})" for w, y in sorted(_why.items()))
        keep = [not d for d in declared_rows]
        rest = [i for i in range(n) if keep[i]]
        if not rest:
            return keep, [], "", False, declared, ()
        if min_cells is None or float(min_cells) <= 0:
            return keep, [], "", False, declared, ()
        if _SPARSE_CHANNEL_COLUMN not in columns:
            return (
                keep, [],
                f"{_SPARSE_CHANNEL_COLUMN!r} absent — gate not applied "
                "(growth_data.csv predates it; re-run growth_analysis to populate it)",
                False, declared, (),
            )
        dropped = []
        for i in rest:
            raw = rows[i].get(_SPARSE_CHANNEL_COLUMN)
            try:
                count = float(raw) if raw is not None else float("nan")
            except (TypeError, ValueError):
                count = float("nan")
            if not (count == count and count < float(min_cells)):
                continue
            keep[i] = False
            # `date` / `microscope` exist only on a study's rows, where
            # "Pos02/mCherry" alone does not say which acquisition it was.
            dropped.append(
                _label(rows[i], ("date", "microscope", "position", "channel",
                                 "split_label"))
                + f" ({count:.0f} cells/frame)"
            )
        coupled = []
        for (_gk, _c), (why, idx) in _coupled(rest, float(min_cells)).items():
            for i in idx:
                keep[i] = False
            coupled.append(
                _label(rows[idx[0]], ("date", "microscope", "position", "channel",
                                      "split_label"))
                + f" ({why})"
            )
        coupled = tuple(sorted(coupled))
        if not dropped:
            return keep, [], "", True, declared, coupled
        return (
            keep, sorted(dropped),
            f"below growth_analysis.min_cells_per_frame={float(min_cells):g}", True,
            declared, coupled,
        )

    return MIN_CELLS_PER_FRAME, sparse_channel_gate


# ─── The data_quality gate ───────────────────────────────────────────────────
@app.cell(hide_code=True)
def _():
    #: COPIED from `friendchip.runners._helpers.factors`: `dq_verdict_of` and
    #: `drop_untrustworthy_acquisitions`, which the study runners
    #: (`growth_significance_multi`, `growth-model --base-dir`) and the warehouse
    #: apply before a study statistic: an acquisition whose `data_quality`
    #: verdict is False leaves, True and blank stay, and an aggregate without
    #: the column is an old table that passes. Without it this notebook showed
    #: an acquisition the stages leave out. A CSV round trip changes
    #: the spelling (`"False"`, `0.0`, NaN, a real bool), so the verdict is read
    #: in every one. `DataQualityGateParityTests` executes this copy against
    #: production; change both or neither.
    def dq_trustworthy_gate(rows, columns):
        """`drop_untrustworthy_acquisitions` over plain rows:
        `(keep, dropped, applied)`.

        `rows` are dicts, one per table row; `columns` are the TABLE's columns,
        because an absent `dq_trustworthy` column is "an old aggregate, passes",
        reported as `applied=False`. `keep` holds one bool per row; `dropped`
        names each acquisition (`date/microscope`) whose verdict is False.
        """

        def _verdict(v):
            if v is None:
                return None
            if not isinstance(v, str):
                try:
                    number = float(v)
                except (TypeError, ValueError):
                    return None
                return None if number != number else bool(number)
            text = v.strip().lower()
            if text in ("true", "1", "1.0", "t"):
                return True
            if text in ("false", "0", "0.0", "f"):
                return False
            return None

        def _label(row):
            parts = []
            for col in ("date", "microscope"):
                if col not in columns:
                    continue
                v = row.get(col)
                if v is None or v != v or (isinstance(v, str) and not v.strip()):
                    continue
                parts.append(str(v))
            return "/".join(parts) if parts else "(unnamed row)"

        if not rows or "dq_trustworthy" not in columns:
            return [True] * len(rows), [], False
        keep = [_verdict(r.get("dq_trustworthy")) is not False for r in rows]
        dropped = sorted({_label(r) for r, k in zip(rows, keep) if not k})
        return keep, dropped, True

    return (dq_trustworthy_gate,)


@app.cell(hide_code=True)
def _(
    MIN_CELLS_PER_FRAME,
    axis,
    cell_type_label,
    dose_group_factor,
    dq_trustworthy_gate,
    growth_all,
    mo,
    pl,
    position_name,
    resolve_dose_axis,
    scope_select,
    sparse_channel_gate,
):
    #: The ONE door to a scope's rows; everything below reads `growth_df`.
    _scoped = (
        growth_all.filter(pl.col("scope").cast(pl.String) == scope_select.value)
        if "scope" in growth_all.columns and not growth_all.is_empty()
        else growth_all
    )
    _n_scoped = _scoped.height
    #: The scope's rows before any gate: whether the dose-response is fitted
    #: within each level of a grouping factor other than the dose
    #: counts its levels here, as `growth_model` does, so a gate's verdict
    #: cannot rename a group.
    _scoped_ungated = _scoped
    #: THE SPARSE-CHANNEL GATE, at the same door: a position × channel below
    #: `MIN_CELLS_PER_FRAME` tracked cells per frame is not a replicate of its
    #: level, and every view below is a level statistic. The DEFAULT threshold,
    #: as `growth_significance_multi` and `growth-model --base-dir` use: an
    #: aggregate has no single experiment's config. NAMED in the sidebar, never
    #: dropped in silence. A position a member DECLARED excluded
    #: leaves through the same door, named with its reason: the
    #: aggregate stamps each member's current declaration on its rows
    #: (`declared_excluded` + `declared_exclusion_reason`).
    _rows = [
        {**_r, "microscope": _r.get("microscope") or None}
        for _r in _scoped.iter_rows(named=True)
    ]
    #: THE DATA_QUALITY GATE, first, at the same door: an
    #: acquisition whose `data_quality` verdict is False is not a replicate of
    #: anything, whatever its counts. NAMED below, never dropped in silence.
    _dq_keep, _dq_dropped, _dq_applied = dq_trustworthy_gate(_rows, _scoped.columns)
    if not all(_dq_keep):
        _scoped = _scoped.filter(pl.Series(_dq_keep, dtype=pl.Boolean))
        _rows = [_r for _r, _k in zip(_rows, _dq_keep) if _k]
    #: The scope's rows past the data-quality gate ALONE, for what the gates
    #: below must not move: where each acquisition's splits begin (the Growth
    #: over time tab's late-start check). A split the sparse, coupled or
    #: declared gate emptied still began when it began.
    growth_trusted_df = _scoped
    #: THE COUPLED GATE: the rows carry their own `identity_role`
    #: and `dose_split` (the aggregate stamps both from each member), so a
    #: chamber whose prototroph or auxotroph partner is below the gate leaves for
    #: both strains, in the members' dose splits only. An aggregate built before
    #: `dose_split` existed couples nothing, and says so below.
    _keep, sparse_dropped, _reason, _applied, declared_dropped, coupled_dropped = sparse_channel_gate(
        _rows, _scoped.columns, MIN_CELLS_PER_FRAME
    )
    _nc_keep, _, _, _, _, _ = sparse_channel_gate(
        _rows, _scoped.columns, MIN_CELLS_PER_FRAME, None, {}, ()
    )
    growth_df = (
        _scoped.filter(pl.Series(_keep, dtype=pl.Boolean))
        if _keep and not all(_keep) else _scoped
    )
    #: THE DOSE the Greulich fit and the normalise-to-zero read: the
    #: members' `dose` binding, which need not be the grouping axis. Resolved
    #: HERE, on this scope's rows past the gates above, as `growth_model`
    #: resolves a study's (after its data-quality and sparse gates, per scope):
    #: a member they leave out does not vote, so an untrustworthy member binding
    #: another dose, or none, does not refuse a fit the runner draws.
    if growth_df.is_empty():
        dose_axis = {**axis, "column": "dose", "reason": None, "note": None}
        if _n_scoped:
            # Every row left: the runner's skip, in its words.
            dose_axis["numeric"] = False
            dose_axis["reason"] = (
                "every acquisition is judged untrustworthy by data_quality "
                f"({', '.join(_dq_dropped)})"
                if growth_trusted_df.is_empty() else
                "every row is a sparse channel or declared excluded "
                f"({_reason or 'growth_analysis.excluded_positions'})"
            )
    else:
        dose_axis = resolve_dose_axis(growth_df, axis)
        # Against the dose resolved past the gates, as the runner's.
        dose_axis["within"] = dose_group_factor(
            _scoped_ungated, dose_axis.get("factor")
        ) if dose_axis["numeric"] else None
        if dose_axis["numeric"]:
            # ONE dose column for every dose view, a number only once the verdict
            # says it is one; on an aggregate without the dose columns, a copy
            # of the grouping level, as before.
            growth_df = growth_df.with_columns(
                pl.col(dose_axis["column"]).cast(pl.Float64, strict=False).alias("dose")
            )
    #: What the gate LEAVES OUT, said once and tidily (the
    #: shape of `study_explore.py`'s note): one summary line, the detail in an
    #: accordion — declared exclusions grouped by (acquisition, reason) with
    #: positions as ranges ("Pos06–10"), sparse chambers grouped by acquisition
    #: and split with their cell type (from the row's own `expt_config`) and
    #: count. Built from the ROWS: the gate run with its count threshold OFF
    #: drops the declared rows alone, so the sparse ones are the rest.
    #: `sparse_channel_gate` (a parity copy) is untouched and its label strings
    #: are not re-parsed.
    def _posnum(v):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None

    def _ranges(nums):
        nums, runs = sorted(set(nums)), []
        for n in nums:
            if runs and n == runs[-1][1] + 1:
                runs[-1][1] = n
            else:
                runs.append([n, n])
        # A chamber run (`Pos04-01–Pos04-03`) names both ends in full; a run
        # never crosses from an image to a chamber (10000 and up), so a plain
        # run's end is its number alone (`Pos03–05`).
        return ", ".join(
            position_name(a) if a == b
            else f"{position_name(a)}–{position_name(b)}" if b >= 10000
            else f"{position_name(a)}–{b:02d}"
            for a, b in runs
        )

    def _cell(text):
        return str(text).replace("|", "\\|").replace("\n", " ")

    _many = len({str(r.get("strain_condition") or "") for r in _rows}) > 1

    def _acq(r):
        _date, _mic = str(r.get("date") or ""), str(r.get("microscope") or "")
        _a = f"{_date} · {_mic}" if _date and _mic else (_date or "?")
        return f"{r.get('experiment_label') or r.get('strain_condition')} · {_a}" \
            if _many else _a

    _decl_keep = (
        sparse_channel_gate(_rows, _scoped.columns, 0)[0]
        if declared_dropped else [True] * len(_rows)
    )
    _by_reason: dict[tuple[str, str], set[int]] = {}
    _sparse: dict[tuple[str, str], dict[tuple[int, str], float]] = {}
    _coupled: dict[tuple[str, str], dict[tuple[int, str], float]] = {}
    for _r, _k, _dk, _nk in zip(
        _rows, _keep or [True] * len(_rows), _decl_keep, _nc_keep or [True] * len(_rows)
    ):
        _n = _posnum(_r.get("position"))
        if _k or _n is None:
            continue
        if not _dk:
            _why = str(_r.get("declared_exclusion_reason") or "no reason recorded")
            _by_reason.setdefault((_acq(_r), _why), set()).add(_n)
            continue
        _cpf = _r.get("cells_per_frame_median")
        _preset = str(_r.get("expt_config") or "").strip() or "default"
        _own = str(_r.get("identity_label") or "").strip()
        if _own:
            _preset = {str(_r.get("channel")): {"label": _own}}
        # Kept by the count alone, so it left for its PARTNER's count: its own
        # cells/frame are not the reason and are not shown as one.
        (_sparse if not _nk else _coupled).setdefault(
            (_acq(_r), str(_r.get("split_label") or "(unsplit)")), {}
        )[(_n, cell_type_label(_r.get("channel"), _preset))] = (
            float(_cpf) if _cpf is not None else float("nan")
        )
    _n_declared = sum(len(v) for v in _by_reason.values())
    _n_sparse = sum(len(v) for v in _sparse.values())
    _n_coupled = sum(len(v) for v in _coupled.values())
    _parts = []
    if _n_declared:
        _parts.append(
            f"**{_n_declared} position(s)** declared excluded "
            f"({len(_by_reason)} reason{'s' if len(_by_reason) != 1 else ''})"
        )
    if _n_sparse:
        _parts.append(f"**{_n_sparse} chamber × cell type** below the sparse-cell gate")
    if _n_coupled:
        _parts.append(
            f"**{_n_coupled} chamber × cell type** whose prototroph / auxotroph "
            "partner is below the sparse-cell gate"
        )
    if _parts:
        _details = []
        if _by_reason:
            _details.append(
                "**Declared exclusions**: out of the study statistics; "
                "each member's own per-position outputs keep them.\n\n"
                "| Acquisition | Positions | Reason |\n|---|---|---|\n"
                + "\n".join(
                    f"| {a} | {_ranges(ns)} | {_cell(why)} |"
                    for (a, why), ns in sorted(_by_reason.items())
                )
            )
        if _sparse:
            _details.append(
                f"**Sparse chambers**: {_reason}, the default (the study statistics' "
                "threshold: an aggregate has no single experiment's config).\n\n"
                "| Acquisition | Split | Chamber · cell type (cells/frame) |\n"
                "|---|---|---|\n"
                + "\n".join(
                    f"| {a} | {sp} | " + ", ".join(
                        f"{position_name(n)} {lab} ({c:g})" if c == c else f"{position_name(n)} {lab}"
                        for (n, lab), c in sorted(cells.items())
                    ) + " |"
                    for (a, sp), cells in sorted(_sparse.items())
                )
            )
        if _coupled:
            _details.append(
                "**Partner below the gate**: in a dose split, a pair whose either "
                "strain is below the threshold leaves for both (the study statistics' "
                "coupled gate); the chamber's own count is fine.\n\n"
                "| Acquisition | Split | Chamber · cell type (own cells/frame) |\n"
                "|---|---|---|\n"
                + "\n".join(
                    f"| {a} | {sp} | " + ", ".join(
                        f"{position_name(n)} {lab} ({c:g})" if c == c else f"{position_name(n)} {lab}"
                        for (n, lab), c in sorted(cells.items())
                    ) + " |"
                    for (a, sp), cells in sorted(_coupled.items())
                )
            )
        sparse_note = mo.vstack([
            mo.callout(mo.md(
                "Left out of every view: " + " · ".join(_parts) + "."
            ), kind="info"),
            mo.accordion({"Which, and why": mo.md("\n\n".join(_details))}),
        ], gap=0.3)
    else:
        sparse_note = mo.md("")
    if _reason and not _applied:
        sparse_note = mo.vstack([sparse_note, mo.callout(mo.md(
            f"**Sparse-channel gate not applied:** {_reason}. Rebuild with "
            "`friendchip aggregate` after re-running `growth_analysis` on the "
            "members; until then every position × channel is included."
        ), kind="warn")])
    if "identity_role" in _scoped.columns and "dose_split" not in _scoped.columns:
        sparse_note = mo.vstack([sparse_note, mo.callout(mo.md(
            "**Coupled gate not applied:** this aggregate has no `dose_split` "
            "column, so no split is known to carry the dose and a partner's count "
            "judges nothing. Rebuild it with `friendchip aggregate`."
        ), kind="warn")])
    if _dq_dropped:
        sparse_note = mo.vstack([mo.callout(mo.md(
            f"**{len(_dq_dropped)} acquisition(s) left out of every view:** "
            f"{', '.join(_dq_dropped)}: their `data_quality` verdict is "
            "untrustworthy (`dq_trustworthy` is False). The study statistics and "
            "the database leave them out too."
        ), kind="warn"), sparse_note], gap=0.3)
    return dose_axis, growth_df, growth_trusted_df, sparse_note


@app.cell(hide_code=True)
def _(alt, cell_type_label_expr, growth_df):
    #: The legend door: every entry names its cell type as the Cell types
    #: control does (`cell_type_label`), over the names the preset spells AND
    #: the aggregate's own channels, so on an aggregate without identity
    #: columns a channel the preset does not name is not a bare fluorophore in
    #: the legend while the control calls it "role not declared".
    #: Call sites pass only the preset.
    _page_channels = tuple(sorted(
        str(c) for c in growth_df["channel"].drop_nulls().unique().to_list()
    )) if "channel" in growth_df.columns else ()

    def cell_type_legend(preset, title="Cell type", channels=_page_channels, **kwargs):
        """The legend of a ``channel:N`` encoding: entries name the cell type.
        Any other value on the same scale (a microscope) passes through."""
        return alt.Legend(
            title=title, labelExpr=cell_type_label_expr(preset, channels), **kwargs
        )

    return (cell_type_legend,)


@app.cell(hide_code=True)
def _(alt, dose_axis, growth_df, mo):
    #: The dose's names and x encoding, from the verdict the scope door took.
    DOSE_LABEL = dose_axis["label"]
    DOSE_SHORT = dose_axis["short"]
    DOSE_NUMERIC = dose_axis["numeric"]

    def dose_x(title=None, **kwargs):
        """The x encoding for the DOSE — the Greulich panel's, always numeric and
        titled with the dose factor, never the grouping axis."""
        return alt.X("dose:Q", title=title or DOSE_LABEL, **kwargs)

    _blocks = []
    if dose_axis["reason"] or not growth_df.is_empty():
        _blocks.append(mo.md(
            f"**Dose:** `{dose_axis['name']}`. The Greulich fit and "
            "normalise-to-zero read it, over this scope's rows past the gates."
            if DOSE_NUMERIC
            else "Dose-response views (Greulich fit, normalise-to-zero) are "
                 f"skipped: {dose_axis['reason'].rstrip('.')}."
        ))
    if dose_axis.get("note") and not growth_df.is_empty():
        _blocks.append(mo.callout(mo.md(f"Dose: {dose_axis['note']}."), kind="warn"))
    dose_note = mo.vstack(_blocks) if _blocks else mo.md("")
    return DOSE_LABEL, DOSE_NUMERIC, DOSE_SHORT, dose_note, dose_x

@app.cell(hide_code=True)
def _(csv_path, mo, pl, read_study_manifest):
    #: The load cell's companion: what `unified_growth_data.csv` was built from.
    #: A separate cell so the re-hash runs once per path, not on every control.
    study_provenance = read_study_manifest(csv_path)
    _p = study_provenance
    _full = (
        "`friendchip study status .` is the full answer (it also finds members "
        "added to or excluded from the registry since the build)."
    )
    if _p["state"] == "absent":
        provenance_line = mo.md("")
        provenance_panel = mo.md("")
    else:
        _when = (
            _p["written"].replace("T", " ")[:16] + " UTC"
            + (" (manifest mtime)" if _p["written_source"] != "manifest" else "")
            if _p["written"] else "at an unrecorded time"
        )
        _scopes = ", ".join(
            f"{name or '(microscope not recorded)'} ×{n}"
            for name, n in sorted(_p["microscopes"].items())
        )
        _built = (
            f"Built {_when} from **{_p['n_members']}** member"
            f"{'' if _p['n_members'] == 1 else 's'}"
            + (f" ({_scopes})" if _scopes else "")
        )
        _changed = [m for m in _p["members"] if m["state"] != "unchanged"]
        if _p["state"] == "unregistered":
            _verdict = mo.callout(mo.md(
                f"**UNREGISTERED**: {_p['reason']}, so nothing records what this "
                "file was built from and its currency cannot be judged. Rebuild it "
                "with `friendchip aggregate --study <study dir>` to register it."
            ), kind="warn")
        elif _p["state"] == "stale":
            _named = "; ".join(
                f"{m['date']} ({m['microscope'] or 'microscope not recorded'}): {m['state']}"
                for m in _changed
            )
            _verdict = mo.callout(mo.md(
                f"**STALE**: {_built}. {len(_changed)} of {_p['n_members']} "
                f"changed since: {_named}. Rebuild with "
                "`friendchip aggregate --study <study dir>`."
            ), kind="danger")
        else:
            _verdict = mo.callout(mo.md(
                f"**Recorded members unchanged**: {_built}; every one re-hashed "
                f"(content + parameters) equal to the build. {_full}"
            ), kind="info")
        # The sidebar gets the verdict in one line; the Overview tab the detail.
        provenance_line = mo.md({
            "unregistered": "**Provenance:** UNREGISTERED, no build record "
                            "(details in *Overview*)",
            "stale": f"**Provenance:** STALE, {len(_changed)} of "
                     f"{_p['n_members']} members changed since the build "
                     "(details in *Overview*)",
        }.get(
            _p["state"],
            f"**Provenance:** built {_p['written'][:10] or 'at an unrecorded time'} "
            f"from {_p['n_members']} members; "
            "recorded members unchanged (full check: `friendchip study status`)",
        ))
        provenance_panel = mo.vstack([
            mo.md("### What this file was built from"),
            _verdict,
            (
                pl.DataFrame(_p["members"]).select(
                    ["date", "microscope", "state", "experiment_dir"]
                )
                if _p["members"] else mo.md("")
            ),
        ])
    return provenance_line, provenance_panel, study_provenance


@app.cell(hide_code=True)
def _(growth_df, mo):
    experiment_options = (
        sorted(growth_df["experiment_label"].drop_nulls().unique().to_list())
        if not growth_df.is_empty() else []
    )

    experiment_title = f"Experiment configuration ({len(experiment_options)} in this study)"
    experiment_dropdown = mo.ui.dropdown(
        options=experiment_options,
        value=experiment_options[0] if experiment_options else None,
        label="",
    )
    #: THE SPLIT — one condition of the timelapse, never pooled with another.
    #: `aggregate` keeps every root's `split_label`; read whole, the per-level
    #: means, the zero-dose baseline and the Greulich fit would each average
    #: every split into one number. One split at a time.
    _splits = (
        sorted({
            str(s) for s in growth_df["split_label"].drop_nulls().unique().to_list()
            if str(s).strip()
        })
        if "split_label" in growth_df.columns else []
    )

    def _is_flagged(v):
        """The aggregate's `dose_split` as a bool: a CSV round trip can leave
        it a string, and `"False"` is not true (the sparse gate's own rule)."""
        if v is None or v != v:
            return False
        if isinstance(v, str):
            return v.strip().lower() in ("true", "1", "yes")
        return bool(v)

    def _default_split(options, dose_tokens):
        """The split the dropdown opens on: the first option (in the dropdown's
        sorted order) that is a declared DOSE split, else the first option;
        None when there is none. A declared dose split is where a dose label
        means something, so that is where a reader starts."""
        dose = {str(t) for t in (dose_tokens or ()) if str(t)}
        return next((o for o in options if o in dose), options[0] if options else None)

    #: Which splits are dose splits: each row's `dose_split`, stamped by the
    #: aggregate from its member's `analysis.factors.dose_splits`. A split with
    #: any flagged row is one. No column (an aggregate built before it) → no
    #: dose split known, and the first split opens.
    _dose = (
        {
            str(r["split_label"])
            for r in growth_df.select(["split_label", "dose_split"])
            .unique().iter_rows(named=True)
            if r["split_label"] is not None and _is_flagged(r["dose_split"])
        }
        if {"split_label", "dose_split"} <= set(growth_df.columns) else set()
    )
    split_title = f"Split ({len(_splits)} available)"
    split_select = mo.ui.dropdown(
        options=_splits or ["(unsplit)"],
        value=_default_split(_splits, _dose) or "(unsplit)",
        label="",
    )
    #: THE INSTRUMENT, offered only when the aggregate records one. A study
    #: spanning two microscopes has replicates whose baselines can differ by
    #: instrument; seeing that is the point of the colour/facet. An aggregate
    #: built before the `microscope` column existed simply does not get the
    #: control — no warning, nothing to fix there.
    _scopes = (
        sorted({
            str(m) for m in growth_df["microscope"].drop_nulls().unique().to_list()
            if str(m).strip()
        })
        if "microscope" in growth_df.columns else []
    )
    microscope_available = bool(_scopes)
    microscope_title = f"Microscope ({len(_scopes)} in this study)"
    microscope_view_select = mo.ui.dropdown(
        options={
            "Not shown": "none",
            "Colour the per-date traces": "colour",
            "One panel per microscope": "facet",
        },
        value="Not shown",
        label="",
    )

    # Displayed in the sidebar (below), not here.
    return (
        experiment_dropdown, experiment_title,
        microscope_available, microscope_title, microscope_view_select,
        split_select, split_title,
    )


@app.cell(hide_code=True)
def _(
    CHANNEL_COLORS,
    by_cell_type,
    cell_type_colours,
    cell_type_label,
    cell_type_table,
    experiment_dropdown,
    growth_df,
    mo,
    pl,
    recorded_colours_note,
    study_preset,
):
    #: WHICH CHANNEL IS WHICH CELL TYPE for the configuration in view, never
    #: picked (a dropdown once let a reader choose the prototroph).
    #: With the members' identity columns the panels group by
    #: CELL TYPE, as a study is (`by_cell_type`), so the picker offers cell
    #: types and each is drawn in its members' identity colour — a member
    #: imaged the other way round is pooled by what it holds, not by its
    #: fluorophore. Without them, the aggregate's `expt_config`
    #: column (each member's binding) names the channels: one value is used as
    #: is; several colour by the most common and SAY so, since then a
    #: channel's means mix strains. Absent or blank is no binding:
    #: green / red, "role not declared".
    _rows = (
        growth_df.filter(pl.col("experiment_label") == experiment_dropdown.value)
        if not growth_df.is_empty() and experiment_dropdown.value is not None
        else growth_df
    )
    _counts: dict[str, set] = {}
    if "expt_config" in _rows.columns and not _rows.is_empty():
        _acq = (
            "biological_replicate" if "biological_replicate" in _rows.columns
            else "date"
        )
        for _p, _a in _rows.select(
            pl.col("expt_config").cast(pl.String).fill_null("").str.strip_chars(),
            pl.col(_acq).cast(pl.String),
        ).unique().iter_rows():
            _counts.setdefault(_p, set()).add(_a)
    _ranked = sorted(_counts.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    _top = _ranked[0][0] if _ranked else ""
    #: The preset the study runners read (`study_preset`): the
    #: members' one declared value, none when they disagree, never the most
    #: common one.
    colour_preset = study_preset(_counts, CHANNEL_COLORS)
    _notes = [recorded_colours_note] if recorded_colours_note else []
    # The members' own identity table: the rows are keyed by cell
    # type, each drawn in its members' identity colour as the study runners
    # reconcile them (`cell_type_colours`) — any vocabulary. A cell type no member colours takes its channel's colour
    # under the preset the study runners read (`study_preset`: the members'
    # one declared value, none when they disagree), as they draw it
    # (`cell_type_table`).
    _typed = by_cell_type(_rows)
    _by_type = "fluor_channel" in _typed.columns
    _identity = {}
    if _by_type and "identity_colour" in _typed.columns and not _typed.is_empty():
        _identity = {
            _ct: {"label": _ct, "color": _col}
            for _ct, _col in sorted(cell_type_colours(
                _typed.select(
                    pl.col("channel").cast(pl.String),
                    pl.col("identity_colour").cast(pl.String),
                ).iter_rows()
            ).items())
        }
    if _by_type:
        colour_preset = cell_type_table(_typed, study_preset(_counts, CHANNEL_COLORS))
    elif _top and _top not in CHANNEL_COLORS:
        # A vocabulary no preset names (the door's "custom": another lab's
        # Culture words or fluorophores). The aggregate carries only its name,
        # not its table, so these colours fall back to the fluorophores
        # — said, not done in silence.
        _notes.append(
            f"The members' cell types are a custom vocabulary (`{_top}`) and the "
            "aggregate carries no identity columns: colours follow the "
            "fluorophores. Rebuild it with `friendchip aggregate`."
        )
    if len(_ranked) > 1 and not _by_type:
        _notes.append(
            "Members of this configuration disagree about which channel carries "
            "which cell type ("
            + "; ".join(f"`{p or 'no binding'}` ×{len(a)}" for p, a in _ranked)
            + ")"
            + (
                f", coloured as `{colour_preset}`, the one binding declared"
                if colour_preset != "default" else
                ", so no binding applies and the channels keep their fluorophore "
                "colours, as the study's figures draw them"
            )
            + "; a channel's pooled means mix strains. Rebuild the aggregate with "
            "`friendchip aggregate` to group by cell type."
        )
    if _top and _top not in CHANNEL_COLORS and not _by_type:
        _notes.append(f"`expt_config` is `{_top}`, not a known binding.")
    if "expt_config" not in growth_df.columns and not growth_df.is_empty():
        _notes.append(
            "This aggregate has no `expt_config` column; rebuild it with "
            "`friendchip aggregate` to colour by cell type."
        )
    if _by_type:
        _swapped = sorted(
            _ct for _ct, _n in _typed.group_by("channel").agg(
                pl.col("fluor_channel").cast(pl.String).n_unique().alias("n")
            ).iter_rows() if _n > 1
        )
        colour_binding_note = (
            "Grouped by cell type, from the members' identity records"
            + (": " + ", ".join(f"`{_ct}`" for _ct in _identity) if _identity else "")
            + "."
            + (
                " Members image " + ", ".join(f"`{_ct}`" for _ct in _swapped)
                + " on different channels; each is pooled by what it holds, not by "
                "its fluorophore."
                if _swapped else ""
            )
        )
    else:
        _shown = (
            ", ".join(f"{v['label']} on {k}" for k, v in colour_preset.items())
            if isinstance(colour_preset, dict) else colour_preset
        )
        colour_binding_note = (
            f"Colours follow the cell type: `{_shown}`, from the members' "
            "`expt_config`."
            if colour_preset != "default" else
            "No cell-type binding declared: channels keep their fluorophore "
            "colours (green / red), labelled *role not declared*."
        )
    colour_binding_note += "".join(f"\n\n⚠ {n}" for n in _notes)
    #: CELL TYPES, not channels: with identity columns the options ARE the
    #: cell types the panels group by (`by_cell_type`); without them each
    #: option names the cell type the binding puts on a channel and maps back
    #: to it. Either way `.value` is what a panel's `channel` column holds.
    _channels = (
        sorted(_typed["channel"].drop_nulls().unique().to_list())
        if not _typed.is_empty() else []
    )
    _ORDER = {"Prototroph": 0, "Auxotroph": 1, "Auxotroph 1": 1, "Auxotroph 2": 2}
    _celltypes = dict(sorted(
        ((cell_type_label(c, colour_preset), str(c)) for c in _channels),
        key=lambda kv: (_ORDER.get(kv[0].split(" (")[0], 3), kv[0]),
    ))
    celltype_title = "Cell types"
    channels_picker = mo.ui.multiselect(
        options=_celltypes, value=list(_celltypes), label="",
    )
    return celltype_title, channels_picker, colour_binding_note, colour_preset


@app.cell(hide_code=True)
def _(
    study_root_input,
    base_dir_title,
    celltype_title,
    channels_picker,
    colour_binding_note,
    experiment_dropdown,
    experiment_title,
    growth_df,
    growth_split_df,
    metric_dropdown,
    metric_title,
    microscope_available,
    microscope_title,
    microscope_view_select,
    mo,
    normalise_checkbox,
    provenance_line,
    scope_select,
    scope_title,
    points_checkbox,
    sparse_note,
    split_select,
    split_title,
):
    #: EVERY shared control lives here, docked beside the panels — the same
    #: chrome as `explore.py` and `study_explore.py`, so a reader who knows one
    #: knows all three. Titles sit ABOVE their control as markdown: inline,
    #: the label takes the left column and the control is squeezed into what
    #: is left — unreadable on a laptop.
    def _field(title, elem):
        return mo.vstack([mo.md(f"**{title}**"), elem], gap=0.2)

    if growth_df.is_empty():
        status = mo.callout(mo.md("No `unified_growth_data.csv` loaded yet."), kind="warn")
    elif "split_label" not in growth_df.columns:
        # An aggregate built before `split_label` existed cannot be narrowed to
        # a split: the split door uses it whole. Say so rather than pool
        # silently (splits are sequential media switches).
        status = mo.callout(
            mo.md(
                "`unified_growth_data.csv` carries no `split_label`, so every "
                "panel here (per-level means, the zero-dose baseline, the Greulich "
                "fit) pools every split. Rebuild it with `friendchip aggregate`."
            ),
            kind="warn",
        )
    else:
        status = mo.md(
            f"**{len(growth_split_df):,}** of {len(growth_df):,} rows in this split"
        )
    mo.sidebar(
        [
            mo.md("## Study Explorer · growth rates"),
            mo.md("*One study: `unified_growth_data.csv` from `friendchip aggregate`. "
                  "Every other analysis is in `study_explore.py`.*"),
            _field(base_dir_title, study_root_input),
            status,
            provenance_line,
            sparse_note,
            mo.md("### Who"),
            _field(experiment_title, experiment_dropdown),
            _field(celltype_title, channels_picker),
            mo.md(f"_{colour_binding_note}_") if "⚠" not in colour_binding_note
            else mo.callout(mo.md(colour_binding_note), kind="warn"),
            mo.md("### What"),
            _field(scope_title, scope_select),
            _field(split_title, split_select),
            _field(metric_title, metric_dropdown),
            *(
                [_field(microscope_title, microscope_view_select)]
                if microscope_available else []
            ),
            normalise_checkbox,
            points_checkbox,
        ],
        width="22rem",
    )
    return


@app.cell(hide_code=True)
def _(mo):
    #: Which tab is open. The tabs element is rebuilt whenever its cell re-runs —
    #: on every control change — and a rebuilt element resets to its first tab.
    get_tab, set_tab = mo.state("Growth")
    return get_tab, set_tab


@app.cell(hide_code=True)
def _(growth_df, pl, split_select):
    #: THE ONE DOOR for the split: every derived table below is built from
    #: this frame, so no per-level mean, baseline or fit can straddle two
    #: media regimes. A table with no `split_label` (an aggregate written
    #: before the column existed) is used whole — one copy is all there is.
    if growth_df.is_empty() or "split_label" not in growth_df.columns:
        growth_split_df = growth_df
    else:
        _want = "" if split_select.value == "(unsplit)" else str(split_select.value)
        growth_split_df = growth_df.filter(
            pl.col("split_label").cast(pl.String).fill_null("") == _want
        )
    return (growth_split_df,)


@app.cell(hide_code=True)
def _(
    across_acquisitions,
    by_cell_type,
    dose_axis,
    growth_split_df,
    metric_dropdown,
    normalise_checkbox,
    per_acquisition,
    with_analysis_value,
):
    #: Every derived table is built from the split door's frame — one media
    #: regime at a time, never pooled — and grouped by CELL TYPE, as a study is
    #: (`by_cell_type`): its `channel` is the cell type from here
    #: on, the fluorophore kept in `fluor_channel`. After the gates, which
    #: judge a (position, fluorophore).
    if growth_split_df.is_empty():
        values_df = acq_df = mean_df = baseline_left_df = growth_split_df
        y_title = metric_dropdown.value or "growth_rate_all_windows"
    else:
        values_df, y_title, baseline_left_df = with_analysis_value(
            by_cell_type(growth_split_df), metric_dropdown.value,
            normalise_checkbox.value, dose_axis,
        )
        acq_df = per_acquisition(values_df)
        mean_df = across_acquisitions(acq_df)
    return acq_df, baseline_left_df, mean_df, values_df, y_title


@app.cell(hide_code=True)
def _(
    axis_note,
    csv_path,
    dose_note,
    growth_df,
    mo,
    overview_intro,
    provenance_panel,
    values_df,
):
    if growth_df.is_empty():
        _parsed_part = mo.md("")
    else:
        _parsed_cols = [
            "strain_condition", "experiment_label", "strain", "carbon_source", "cm_range",
        ]
        _parsed = values_df.select(_parsed_cols).unique().sort(
            ["experiment_label", "strain_condition", "strain", "carbon_source", "cm_range"]
        )
        _parsed_part = mo.vstack([
            mo.md(
                "### Parsed experiment table\n\n"
                f"Read from `{csv_path}`  \n"
                f"Rows: **{growth_df.height:,}** raw, **{values_df.height:,}** usable."
            ),
            _parsed,
        ])
    overview_panel = mo.vstack(
        [overview_intro, provenance_panel, axis_note, dose_note, _parsed_part]
    )
    return (overview_panel,)


@app.cell(hide_code=True)
def _(
    acq_df,
    baseline_left_df,
    channels_picker,
    experiment_dropdown,
    mean_df,
    pl,
    values_df,
):
    #: The experiment and channels the Growth and Dose–response tabs draw.
    chosen_experiment = experiment_dropdown.value
    chosen_channels = list(channels_picker.value or [])
    if chosen_experiment is None:
        chosen_rows_df = chosen_acq_df = chosen_mean_df = values_df
        chosen_baseline_left_df = baseline_left_df
    else:
        _keep = (pl.col("experiment_label") == chosen_experiment) & pl.col(
            "channel"
        ).is_in(chosen_channels)

        def _pick(frame):
            if {"experiment_label", "channel"} <= set(frame.columns):
                return frame.filter(_keep)
            return frame

        chosen_rows_df = _pick(values_df)
        chosen_acq_df = _pick(acq_df)
        chosen_mean_df = _pick(mean_df)
        # Every group the normalise left out is named, even when it left out
        # all of them (an empty `values_df`).
        chosen_baseline_left_df = _pick(baseline_left_df)
    return (
        chosen_acq_df,
        chosen_baseline_left_df,
        chosen_channels,
        chosen_experiment,
        chosen_mean_df,
        chosen_rows_df,
    )



@app.cell(hide_code=True)
def _(
    growth_split_df, metric_dropdown, mo, pl, chosen_experiment, scope_select,
    split_select,
):
    #: A metric the aggregate lacks — outright, or for some acquisitions — is
    #: SAID, never drawn as an empty chart or quietly replaced. `aggregate` writes
    #: the biomass-weighted and cell-number columns blank for a member analysed
    #: before they existed, and those rows then drop out of
    #: this metric's panels only. The two reported rates are required columns.
    #: The two rates over every cell of the channel exist for the whole chamber
    #: only: `growth_analysis` writes neither for an interface scope, so there no
    #: re-run fills them.
    _metric = metric_dropdown.value or "growth_rate_all_windows"
    _rerun = (
        "Re-run `friendchip growth_analysis` on the members that lack it, then "
        "`friendchip aggregate`."
    )
    _whole_only = _metric in (
        "growth_rate_cell_number_all_windows",
        "growth_rate_biomass_weighted_whole_channel",
    )
    # scope-door-exempt: template copy (cannot import io.scopes)
    _interface = (scope_select.value or "whole_chamber") != "whole_chamber"
    _text = ""
    if growth_split_df.is_empty() or _metric in ("growth_rate", "growth_rate_all_windows"):
        pass
    elif _whole_only and _interface:
        _text = (
            f"`{_metric}` needs every cell of the chamber, so it exists for the "
            "whole chamber only. Choose the whole chamber as the analysis scope, or "
            "another growth metric."
        )
    elif _metric not in growth_split_df.columns:
        _text = (
            f"`{_metric}` is not in this `unified_growth_data.csv`: it was "
            "aggregated before `growth_analysis` wrote that column, so this "
            f"metric has nothing to show. {_rerun}"
        )
    elif chosen_experiment is not None and "biological_replicate" in growth_split_df.columns:
        _have = (
            growth_split_df.filter(pl.col("experiment_label") == chosen_experiment)
            .group_by("biological_replicate")
            .agg(pl.col(_metric).is_not_null().any().alias("_has"))
        )
        _lacking = sorted(
            str(r) for r in _have.filter(~pl.col("_has"))["biological_replicate"].to_list()
        )
        if _lacking and len(_lacking) == _have.height:
            _text = (
                f"`{_metric}` is not in this table for **{chosen_experiment}** in "
                f"split `{split_select.value}`: every acquisition was analysed "
                f"before the column existed. {_rerun}"
            )
        elif _lacking:
            _text = (
                f"`{_metric}` is blank for {len(_lacking)} of {_have.height} "
                f"acquisitions of **{chosen_experiment}** in split "
                f"`{split_select.value}` ({', '.join(_lacking)}). They were analysed "
                "before the column existed and are left out of this metric's "
                f"panels. {_rerun}"
            )
    metric_note = mo.callout(mo.md(_text), kind="warn") if _text else None
    return (metric_note,)



@app.cell(hide_code=True)
def _(font_slider):
    #: One font slider per figure, made here and read where the
    #: figure is drawn: a widget read in the cell that made it is inert.
    growth_font = font_slider()
    dose_font = font_slider()
    canvas_font = font_slider()
    gtime_font = font_slider()
    return canvas_font, dose_font, growth_font, gtime_font


@app.cell(hide_code=True)
def _(
    AXIS_NUMERIC,
    DOSE_NUMERIC,
    DOSE_SHORT,
    across_acquisitions,
    alt,
    cell_type_label,
    channel_hex,
    chosen_acq_df,
    chosen_baseline_left_df,
    chosen_experiment,
    chosen_mean_df,
    chosen_rows_df,
    dose_axis,
    figure,
    font_px,
    growth_font,
    level_x,
    metric_note,
    microscope_available,
    microscope_view_select,
    mo,
    no_baseline_callout,
    normalise_checkbox,
    cell_type_legend,
    colour_preset,
    pl,
    points_checkbox,
    scope_select,
    split_select,
    y_title,
):
    _scope_mode = microscope_view_select.value if microscope_available else "none"
    if _scope_mode != "none" and "microscope" not in chosen_acq_df.columns:
        _scope_mode = "none"
    #: Colours of the microscopes, after the channels' own, in one scale.
    _instrument_hues = (
        "#1f77b4", "#ff7f0e", "#17becf", "#8c564b", "#e377c2", "#7f7f7f",
    )
    _unrecorded = "(microscope not recorded)"

    def _named_instruments(frame):
        """`frame` with a blank microscope spelled out, so a legend can name it."""
        if "microscope" not in frame.columns:
            return frame
        return frame.with_columns(
            pl.when(pl.col("microscope") == "")
            .then(pl.lit(_unrecorded))
            .otherwise(pl.col("microscope"))
            .alias("microscope")
        )

    def _growth_layers(acq, mean, raw, colour_by_scope):
        """The layers of one growth panel, in drawing order."""
        _src = acq if not acq.is_empty() else mean
        domain = sorted(_src["channel"].drop_nulls().unique().to_list())
        hues = [channel_hex(c, colour_preset) for c in domain]
        if colour_by_scope:
            scopes = sorted(acq["microscope"].drop_nulls().unique().to_list())
            domain += scopes
            hues += [_instrument_hues[i % len(_instrument_hues)] for i in range(len(scopes))]
        scale = alt.Scale(domain=domain, range=hues)
        layers = []
        if not acq.is_empty():
            if AXIS_NUMERIC:
                mark = alt.Chart(acq).mark_line(
                    point=True,
                    opacity=0.55 if colour_by_scope else 0.28,
                    strokeWidth=1.6 if colour_by_scope else 1.4,
                )
            else:
                mark = alt.Chart(acq).mark_point(
                    opacity=0.6 if colour_by_scope else 0.45, size=40,
                )
            enc = {
                "x": level_x(),
                "y": alt.Y("value:Q", title=y_title),
                "color": alt.Color(
                    "microscope:N" if colour_by_scope else "channel:N",
                    scale=scale,
                    legend=cell_type_legend(
                        colour_preset,
                        title="Cell type / microscope" if colour_by_scope else "Cell type",
                    ),
                ),
                "detail": alt.Detail(["channel", "biological_replicate"]),
            }
            if colour_by_scope and AXIS_NUMERIC:
                enc["strokeDash"] = alt.StrokeDash(
                    "channel:N",
                    legend=cell_type_legend(
                        colour_preset, title="Cell type (per-date traces)",
                        symbolType="stroke",
                    ),
                )
            elif colour_by_scope:
                enc["shape"] = alt.Shape(
                    "channel:N",
                    legend=cell_type_legend(
                        colour_preset, title="Cell type (per-date traces)"
                    ),
                )
            layers.append(mark.encode(**enc))
        if not mean.is_empty():
            spread = pl.col("sem").fill_null(0)
            bars = mean.with_columns(
                (pl.col("value") - spread).alias("ymin"),
                (pl.col("value") + spread).alias("ymax"),
            )
            if AXIS_NUMERIC:
                thick = alt.Chart(bars).mark_line(point=True, strokeWidth=4.2)
            else:
                thick = alt.Chart(bars).mark_point(size=140, filled=True)
            layers.append(thick.encode(
                x=level_x(),
                y=alt.Y("value:Q", title=y_title),
                color=alt.Color(
                    "channel:N", scale=scale, legend=cell_type_legend(colour_preset),
                ),
            ))
            layers.append(alt.Chart(bars).mark_rule(strokeWidth=1.6, opacity=0.9).encode(
                x=level_x(),
                y=alt.Y("ymin:Q"),
                y2=alt.Y2("ymax"),
                color=alt.Color(
                    "channel:N", scale=scale, legend=cell_type_legend(colour_preset),
                ),
            ))
        if points_checkbox.value and not raw.is_empty():
            layers.append(
                alt.Chart(raw).mark_point(opacity=0.18, size=28, filled=True).encode(
                    x=level_x(),
                    y=alt.Y("analysis_value:Q"),
                    color=alt.Color(
                        "channel:N", scale=scale,
                        legend=cell_type_legend(colour_preset),
                    ),
                )
            )
        if " / " in y_title:
            layers.append(
                alt.Chart(pl.DataFrame({"y": [1.0]}))
                .mark_rule(color="black", strokeDash=[4, 4], opacity=0.7)
                .encode(y=alt.Y("y:Q"))
            )
        return layers

    _notes = []
    if metric_note is not None:
        _notes.append(metric_note)
    _baseline_note = no_baseline_callout(
        chosen_baseline_left_df, DOSE_SHORT,
        name=lambda ch: cell_type_label(ch, colour_preset),
        consequence="The groups listed are left out of this normalised view.",
    )
    if _baseline_note is not None:
        _notes.append(_baseline_note)
    if normalise_checkbox.value and not DOSE_NUMERIC:
        _notes.append(mo.callout(mo.md(
            f"Normalisation is off: {dose_axis['reason'].rstrip('.')}. The values "
            "shown are unnormalised."
        ), kind="info"))
    if chosen_mean_df.is_empty() and chosen_acq_df.is_empty():
        _msg = (
            "No rows match the current experiment/channel selection."
            if chosen_experiment is not None
            else "Enter a study root directory above to begin."
        )
        _chart = (
            alt.Chart(pl.DataFrame({"x": [0.0], "y": [0.0], "msg": [_msg]}))
            .mark_text(fontSize=font_px(14, growth_font))
            .encode(
                x=alt.X("x:Q", axis=None), y=alt.Y("y:Q", axis=None), text="msg:N",
            )
            .properties(width="container", height=400)
        )
    elif _scope_mode == "facet":
        _acq = _named_instruments(chosen_acq_df)
        _raw = _named_instruments(chosen_rows_df)
        _panels = []
        for _m in sorted(_acq["microscope"].drop_nulls().unique().to_list()):
            _p_acq = _acq.filter(pl.col("microscope") == _m)
            _p_mean = across_acquisitions(_p_acq.drop("microscope"))
            _p_raw = (
                _raw.filter(pl.col("microscope") == _m)
                if "microscope" in _raw.columns else _raw.head(0)
            )
            _n = _p_acq["biological_replicate"].n_unique()
            _panels.append(
                alt.layer(*_growth_layers(_p_acq, _p_mean, _p_raw, False))
                .properties(
                    title=f"{_m} — {_n} replicate{'' if _n == 1 else 's'}",
                    width=380,
                    height=420,
                )
                .resolve_scale(color="shared")
            )
        _chart = (
            alt.hconcat(*_panels)
            .resolve_scale(y="shared", color="shared")
            .properties(title=chosen_experiment or "")
        )
        _notes.append(mo.md(
            "One panel per microscope. The thick line in each averages **that "
            "instrument's** replicates (± SEM across them); it is not the "
            "study-wide average."
        ))
    else:
        _colour = _scope_mode == "colour"
        _acq = _named_instruments(chosen_acq_df) if _colour else chosen_acq_df
        _chart = (
            alt.layer(*_growth_layers(_acq, chosen_mean_df, chosen_rows_df, _colour))
            .properties(title=chosen_experiment or "", width="container", height=500)
            .resolve_scale(color="shared")
        )
        if _colour:
            _notes.append(mo.md(
                "Per-acquisition traces are coloured by **microscope** and dashed "
                "by channel; the thick line is still the study-wide replicate "
                "average of each channel."
            ))
    _chart = figure(
        _chart,
        f"growth_{chosen_experiment or 'study'}_{scope_select.value}"
        f"_{split_select.value}",
        growth_font,
    )
    growth_view = mo.vstack([*_notes, _chart]) if _notes else _chart
    return (growth_view,)



@app.cell(hide_code=True)
def _(AXIS_SHORT, chosen_acq_df, chosen_rows_df, format_level, growth_view, mo, pl):
    def _with_level_label(frame):
        return frame.with_columns(
            pl.col("level").map_elements(format_level, return_dtype=pl.String)
            .alias(AXIS_SHORT)
        )

    if chosen_acq_df.is_empty():
        _acq_coverage = pl.DataFrame()
    else:
        _inst = ["microscope"] if "microscope" in chosen_acq_df.columns else []
        _acq_coverage = _with_level_label(
            chosen_acq_df.select(
                ["date", *_inst, "channel", "level", "n_positions", "value", "std"]
            ).sort(["channel", "date", *_inst, "level"])
        ).select(["date", *_inst, "channel", AXIS_SHORT, "n_positions", "value", "std"])
    if chosen_rows_df.is_empty():
        _position_counts = pl.DataFrame()
    else:
        # A replicate is one ACQUISITION (`biological_replicate`: a date on a
        # microscope), and Pos01 of two acquisitions is two chambers.
        _position_counts = _with_level_label(
            chosen_rows_df.group_by(["channel", "level"])
            .agg(
                pl.col("analysis_value").count().alias("n_rows"),
                pl.col("biological_replicate").n_unique().alias("n_acquisitions"),
                pl.struct("biological_replicate", "position").n_unique()
                .alias("n_positions"),
            )
            .sort(["channel", "level"])
        ).select([AXIS_SHORT, "channel", "n_rows", "n_acquisitions", "n_positions"])
    growth_panel = mo.vstack([
        growth_view,
        mo.md("### Coverage"),
        mo.md("Each per-acquisition trace is the mean over that acquisition's positions."),
        _position_counts,
        mo.md(f"The date / channel / {AXIS_SHORT} values behind the faint lines:"),
        _acq_coverage,
    ])
    return (growth_panel,)



@app.cell(hide_code=True)
def _(
    by_cell_type, by_dose_group, cell_type_colours, chosen_rows_df, dose_axis,
    fit_dose_response, greulich_input, metric_dropdown, pl,
):
    #: The notebook's own Greulich fit of the selected rows over the members'
    #: dose (only where it is one), and the acquisitions it left out
    #: for want of a positive dose-0 mean. Grouped by cell type, as the
    #: runner's study fit, and within each level of a grouping factor other
    #: than the dose (`dose_axis["within"]`); each type drawn in its
    #: members' identity colour, each level in its own line and marker.
    dose_input_df, dose_left_df = greulich_input(
        chosen_rows_df, metric_dropdown.value, dose_axis
    )
    fit_results_df, fit_curve_df = fit_dose_response(dose_input_df)
    _rows = by_cell_type(chosen_rows_df)
    _typed = {"fluor_channel", "identity_colour"} <= set(_rows.columns)
    dose_type_colours = cell_type_colours(
        _rows.select(
            pl.col("channel").cast(pl.String),
            pl.col("identity_colour").cast(pl.String),
        ).iter_rows()
        if _typed and not _rows.is_empty() else ()
    )
    #: Each per-level group's cell type and its level's rank (line and marker),
    #: and the runner's refusal of a row with no level, said on the panel.
    _grouped, dose_group_refusal = by_dose_group(_rows, dose_axis.get("within"))
    dose_group_base, dose_group_rank = {}, {}
    if "_group_base" in _grouped.columns and not _grouped.is_empty():
        _pairs = _grouped.select(
            pl.col("channel"), pl.col("_group_base"), pl.col("_group_level")
        ).unique().iter_rows()
        _pairs = sorted(_pairs, key=lambda r: str(r[0]))
        dose_group_base = {k: b for k, b, _lv in _pairs}

        def _order(text):
            try:
                return (0, float(text), "")
            except ValueError:
                return (1, 0.0, text)

        _levels = sorted({lv for _k, _b, lv in _pairs if lv is not None}, key=_order)
        dose_group_rank = {
            k: _levels.index(lv) for k, _b, lv in _pairs if lv is not None
        }
    return (
        dose_group_base,
        dose_group_rank,
        dose_group_refusal,
        dose_input_df,
        dose_left_df,
        dose_type_colours,
        fit_curve_df,
        fit_results_df,
    )


@app.cell(hide_code=True)
def _(DOSE_NUMERIC, DOSE_SHORT, dose_axis, mo):
    fit_labels_checkbox = mo.ui.checkbox(value=True, label="Show fit parameters in plot")
    #: The dose is the members' `dose` binding, not the grouping axis;
    #: where there is none to fit, the runner's own reason; an aggregate from
    #: before the dose columns is fitted on its grouping level, and says so.
    _whose = (
        "the members' dose" if dose_axis["column"] == "dose" else "the grouping level"
    )
    #: Within each level of a grouping factor other than the dose, one curve
    #: per (cell type, level), as the runner fits the study.
    _within = dose_axis.get("within")
    _per = (
        f"per cell type and `{_within}` level, as `growth_model` fits a study "
        f"whose members vary `{_within}` beside the dose (one curve per level, "
        "none across them)"
        if _within else "per cell type as `growth_model` fits a study"
    )
    dose_intro = mo.vstack([
        mo.md(
            f"Fitted against {_whose}, `{dose_axis['name']}`, {_per}: a member "
            "imaged the other way round pools its prototroph with the others' "
            "prototrophs. Each group and acquisition is normalised to its own "
            f"`{DOSE_SHORT}`=0 mean before fitting."
            if DOSE_NUMERIC else
            f"**Not applicable:** {dose_axis['reason'].rstrip('.')}. A "
            "dose-response curve needs an ordered numeric dose with a zero."
        ),
        *([mo.callout(mo.md(f"Dose: {dose_axis['note']}."), kind="warn")]
          if dose_axis.get("note") else []),
    ])
    return dose_intro, fit_labels_checkbox


@app.cell(hide_code=True)
def _(
    DOSE_NUMERIC,
    DOSE_SHORT,
    alt,
    cell_type_label,
    channel_hex,
    chosen_baseline_left_df,
    chosen_experiment,
    dose_font,
    dose_group_base,
    dose_group_rank,
    dose_group_refusal,
    dose_input_df,
    dose_intro,
    dose_left_df,
    dose_type_colours,
    dose_x,
    figure,
    fit_curve_df,
    fit_labels_checkbox,
    fit_results_df,
    font_px,
    metric_dropdown,
    metric_note,
    mo,
    no_baseline_callout,
    cell_type_legend,
    colour_preset,
    pl,
    scope_select,
    split_select,
    unconstrained_note,
):
    _metric = metric_dropdown.value or "growth_rate_all_windows"
    if dose_input_df.is_empty():
        _plot = pl.DataFrame()
    else:
        _plot = dose_input_df.filter(pl.col("channel").str.to_lowercase() != "phase")
    if _plot.is_empty():
        _msg = (
            f"Not fitted: {dose_group_refusal}" if dose_group_refusal else
            f"No non-phase rows with matched {DOSE_SHORT}=0 controls available for "
            "Greulich fitting."
            if DOSE_NUMERIC else
            "No dose to fit: dose-response fitting does not apply."
        )
        _dose_chart = (
            alt.Chart(pl.DataFrame({"x": [0.0], "y": [0.0], "msg": [_msg]}))
            .mark_text(fontSize=font_px(13, dose_font))
            .encode(
                x=alt.X("x:Q", axis=None), y=alt.Y("y:Q", axis=None), text="msg:N",
            )
            .properties(width="container", height=400)
        )
    else:
        # The group is the cell type (the runner's study fit): each in its
        # members' identity colour, else its fluorophore's. Within a grouping
        # level the group keeps its cell type's colour and takes
        # its level's line and marker, as the runner's figure does.
        _chs = sorted(_plot["channel"].drop_nulls().unique().to_list())
        _type_of = {c: dose_group_base.get(c, c) for c in _chs}
        #: A per-level group's name (`GFP (role not declared) [Medium: M9]`) is
        #: longer than Vega-Lite's default label limit, which cut it before the
        #: level, the one part telling two curves apart.
        _label_limit = 400
        _scale = alt.Scale(
            domain=_chs,
            range=[dose_type_colours.get(_type_of[c])
                   or channel_hex(_type_of[c], colour_preset) for c in _chs],
        )
        _dashes = ([], [8, 4], [2, 3], [8, 3, 2, 3])
        _shapes = ("circle", "triangle-up", "square", "diamond", "triangle-down",
                   "cross")
        _rank = [dose_group_rank.get(c, 0) for c in _chs]
        _dash = (
            {"strokeDash": alt.StrokeDash(
                "channel:N", legend=None, scale=alt.Scale(
                    domain=_chs, range=[_dashes[r % len(_dashes)] for r in _rank]))}
            if dose_group_rank else {}
        )
        _shape = (
            {"shape": alt.Shape(
                "channel:N", legend=None, scale=alt.Scale(
                    domain=_chs, range=[_shapes[r % len(_shapes)] for r in _rank]))}
            if dose_group_rank else {}
        )
        _spread = pl.col("sem").fill_null(0)
        _bars = _plot.with_columns(
            (pl.col("value") - _spread).alias("ymin"),
            (pl.col("value") + _spread).alias("ymax"),
        )
        _layers = [
            alt.Chart(_bars).mark_point(size=49, filled=True).encode(
                x=dose_x(),
                y=alt.Y("value:Q", title=f"{_metric} / matched {DOSE_SHORT}=0 mean"),
                color=alt.Color(
                    "channel:N", scale=_scale,
                    legend=cell_type_legend(colour_preset, labelLimit=_label_limit),
                ),
                tooltip=[
                    alt.Tooltip("channel:N"),
                    alt.Tooltip("dose:Q"),
                    alt.Tooltip("value:Q"),
                    alt.Tooltip("n_biological_replicates:Q"),
                ],
                **_shape,
            ),
            alt.Chart(_bars).mark_rule(strokeWidth=1.5, opacity=0.9).encode(
                x=dose_x(),
                y=alt.Y("ymin:Q"),
                y2=alt.Y2("ymax"),
                color=alt.Color(
                    "channel:N", scale=_scale,
                    legend=cell_type_legend(colour_preset, labelLimit=_label_limit),
                ),
            ),
        ]
        if not fit_curve_df.is_empty():
            _layers.append(alt.Chart(fit_curve_df).mark_line(strokeWidth=2.7).encode(
                x=dose_x(),
                y=alt.Y("value:Q"),
                color=alt.Color(
                    "channel:N", scale=_scale,
                    legend=cell_type_legend(colour_preset, labelLimit=_label_limit),
                ),
                **_dash,
            ))
        #: The parameter boxes, a chart of their own under the panel:
        #: laid over the panel at a fixed stride they covered one another and the
        #: points once there were four groups, as the runner's did inside its
        #: panel past two (`PARAMETER_BOXES_IN_PANEL_MAX`). With boxes the
        #: figure is two charts, which take a fixed width, not the container's.
        _boxes = None
        _panel_px = 900
        _box_columns = 2
        if (
            fit_labels_checkbox.value
            and not fit_results_df.is_empty()
            and "status" in fit_results_df.columns
        ):
            _shown = fit_results_df.filter(
                pl.col("status").str.starts_with("fit ok")
                | pl.col("status").str.starts_with("unconstrained")
            )
            if not _shown.is_empty():
                def _num(col, places):
                    return pl.col(col).round(places).cast(pl.String)

                # The potency first, tagged from its OWN flag: IC50* past the top
                # says nothing about the half dose, which is never below it
                # (the runner's figure box).
                _half_tag = (
                    pl.when(
                        pl.col("half_inhibition_dose_extrapolated")
                        .cast(pl.Boolean).fill_null(False)
                    )
                    .then(pl.lit(" (extrapolated)"))
                    .otherwise(pl.lit(""))
                )
                _half_text = (
                    pl.when(pl.col("half_inhibition_dose").is_nan())
                    .then(pl.lit("beyond 10× the top dose"))
                    .otherwise(_num("half_inhibition_dose", 3))
                )
                # A box per curve: named by its group where a type has one per
                # level (the strain alone cannot tell them apart). An
                # unconstrained fit's box ends in the runner's note and has a
                # dashed edge, as on `growth_model`'s figure: its curve is drawn,
                # and its R² alone would read as a good fit.
                _notes = [
                    unconstrained_note(st, ic, se)
                    if str(st or "").startswith("unconstrained") else ""
                    for st, ic, se in _shown.select(
                        "status", "IC50", "IC50_se"
                    ).iter_rows()
                ]
                _head = (
                    [pl.col("channel"), pl.lit("\n")] if dose_group_rank else []
                )
                _labels = _shown.with_row_index("_r").with_columns(
                    pl.concat_str([
                        *_head,
                        pl.col("strain"),
                        pl.lit("\nhalf-inhibition dose="), _half_text, _half_tag,
                        pl.lit("\nIC50*="), _num("IC50", 3),
                        pl.lit(" ± "), _num("IC50_se", 2), pl.lit(" (SE)"),
                        pl.lit("\nρ=λ0*/λ0="), _num("lambda0_star", 3),
                        pl.lit(" ± "), _num("lambda0_star_se", 2), pl.lit(" (SE)"),
                        pl.lit("\nR²="), _num("R2", 3),
                    ]).alias("label"),
                    pl.Series("_note", _notes, dtype=pl.String),
                ).with_columns(
                    pl.when(pl.col("_note") != "")
                    .then(pl.concat_str([pl.col("label"), pl.lit("\n"), pl.col("_note")]))
                    .otherwise(pl.col("label"))
                    .alias("label"),
                    pl.when(pl.col("_note") != "")
                    .then(pl.lit("not constrained"))
                    .otherwise(pl.lit("constrained"))
                    .alias("constraint"),
                    (pl.col("_r") % _box_columns).alias("_col"),
                    (pl.col("_r") // _box_columns).alias("_row"),
                )
                _n_rows = (_labels.height + _box_columns - 1) // _box_columns
                _lines = 1 + int(
                    _labels["label"].fill_null("").str.count_matches("\n").max() or 0
                )
                _box_px = font_px(9, dose_font) * 1.3 * _lines + 16
                _cells = _labels.with_columns(
                    (pl.col("_col") + 0.01).alias("x0"),
                    (pl.col("_col") + 0.99).alias("x1"),
                    (pl.col("_row") + 0.04).alias("y0"),
                    (pl.col("_row") + 0.96).alias("y1"),
                    (pl.col("_col") + 0.025).alias("tx"),
                    (pl.col("_row") + 0.04 + 8 / _box_px).alias("ty"),
                )
                _bx = alt.Scale(domain=[0, _box_columns], nice=False, zero=False)
                _by = alt.Scale(domain=[0, _n_rows], nice=False, zero=False,
                                reverse=True)
                def _frame(constraint, dash):
                    # A rect draws a dash given as a mark property; the
                    # strokeDash channel is not drawn on a rect.
                    return (
                        alt.Chart(_cells)
                        .transform_filter(alt.datum.constraint == constraint)
                        .mark_rect(fillOpacity=0, strokeWidth=1.3, strokeDash=dash)
                        .encode(
                            x=alt.X("x0:Q", scale=_bx, axis=None), x2="x1:Q",
                            y=alt.Y("y0:Q", scale=_by, axis=None), y2="y1:Q",
                            stroke=alt.Stroke("channel:N", scale=_scale, legend=None),
                        )
                    )

                _boxes = alt.layer(
                    _frame("constrained", [1, 0]),
                    _frame("not constrained", [6, 4]),
                    alt.Chart(_cells).mark_text(
                        align="left", baseline="top", lineBreak="\n",
                        fontSize=font_px(9, dose_font),
                    ).encode(
                        x=alt.X("tx:Q", scale=_bx, axis=None),
                        y=alt.Y("ty:Q", scale=_by, axis=None),
                        text="label:N",
                        color=alt.Color(
                            "channel:N", scale=_scale,
                            legend=cell_type_legend(
                                colour_preset, labelLimit=_label_limit
                            ),
                        ),
                    ),
                ).properties(
                    width=_panel_px, height=_n_rows * _box_px, view={"stroke": None},
                )
        _layers.append(
            alt.Chart(pl.DataFrame({"y": [1.0]}))
            .mark_rule(color="black", strokeDash=[4, 4], opacity=0.7)
            .encode(y=alt.Y("y:Q"))
        )
        _dose_chart = (
            alt.layer(*_layers)
            .properties(
                title=f"Greulich et al. (2015) model fit: {chosen_experiment or ''}",
                width="container" if _boxes is None else _panel_px,
                height=500,
            )
            .resolve_scale(color="shared")
        )
        if _boxes is not None:
            _dose_chart = alt.vconcat(_dose_chart, _boxes).resolve_scale(
                color="shared"
            )
    #: The runner's stored fit of each metric, by its filename token. Only these
    #: four are fitted by `growth_model`; there is no fallback for the others.
    _stored_fit_token = {
        "growth_rate": "positive_only",
        "growth_rate_all_windows": "all_windows",
        "growth_rate_biomass_weighted_positive_only": "positive_only_biomass_weighted",
        "growth_rate_biomass_weighted_all_windows": "all_windows_biomass_weighted",
    }.get(_metric)
    #: What the ± in a box is. The runner's figure prints its profile-likelihood
    #: 95% intervals there; this fit has no such interval and the aggregate
    #: carries none, so the box keeps the standard error and says so.
    _se_is = (
        "The ± in each fit's box is one standard error of this fit, not a "
        "confidence interval"
    )
    if not DOSE_NUMERIC:
        _fit_source = mo.md("")
    elif _stored_fit_token:
        _fit_source = mo.md(
            f"_The notebook fits `{_metric}` itself; each member's own "
            f"`growth_model` fit of this metric is its "
            f"`greulich_model_results_{_stored_fit_token}*.csv`. {_se_is}: the "
            "95% intervals, which can be lopsided or open at one end, are that "
            "table's `IC50_ci95_low` / `IC50_ci95_high` and "
            "`lambda0_star_ci95_low` / `lambda0_star_ci95_high`._"
        )
    else:
        _fit_source = mo.md(
            f"_The notebook fits `{_metric}` itself. **`growth_model` has no fit "
            "for this metric**: the stage fits only the two reported rates and "
            "their biomass-weighted twins, so there is no stored verdict to set "
            f"this curve against. {_se_is}._"
        )
    # The acquisitions without a positive level-0 mean are named: by the fit's
    # own door, or, when the normalise toggle already took them out of the
    # selected rows, by the toggle's (the same rule over the same groups).
    _baseline_note = no_baseline_callout(
        dose_left_df if not dose_left_df.is_empty() else chosen_baseline_left_df,
        DOSE_SHORT,
        name=lambda ch: cell_type_label(ch, colour_preset),
        consequence="The groups listed are left out of the fit.",
    ) if DOSE_NUMERIC else None
    greulich_panel = mo.vstack([
        dose_intro,
        _fit_source,
        *([metric_note] if metric_note is not None else []),
        *([_baseline_note] if _baseline_note is not None else []),
        fit_labels_checkbox,
        figure(
            _dose_chart,
            f"greulich_{_metric}_{chosen_experiment or 'study'}"
            f"_{scope_select.value}_{split_select.value}",
            dose_font,
        ),
        fit_results_df,
    ])
    return (greulich_panel,)



@app.cell(hide_code=True)
def _(acq_df, mean_df, mo):
    #: Every trace of the split, whatever the sidebar selects: averages first,
    #: then one per acquisition. `" :: "` separates the parts of an option.
    _average_traces = (
        sorted(
            f"AVG :: {e} :: {c}"
            for e, c in mean_df.select(["experiment_label", "channel"]).unique().iter_rows()
        )
        if not mean_df.is_empty() else []
    )
    _acquisition_traces = (
        sorted(
            f"DATE :: {e} :: {r} :: {c}"
            for e, r, c in acq_df.select(
                ["experiment_label", "biological_replicate", "channel"]
            ).unique().iter_rows()
        )
        if not acq_df.is_empty() else []
    )
    canvas_picker = mo.ui.multiselect(
        options=[*_average_traces, *_acquisition_traces],
        value=[],
        label="Add traces to comparison canvas",
    )
    return (canvas_picker,)


@app.cell(hide_code=True)
def _(
    AXIS_NUMERIC,
    acq_df,
    alt,
    canvas_font,
    canvas_picker,
    figure,
    font_px,
    level_x,
    mean_df,
    mo,
    pl,
    scope_select,
    split_select,
    y_title,
):
    _pieces = []
    for _option in canvas_picker.value:
        _parts = _option.split(" :: ")
        if _parts[0] == "AVG" and len(_parts) == 3:
            _, _experiment, _channel = _parts
            _piece = mean_df.filter(
                (pl.col("experiment_label") == _experiment)
                & (pl.col("channel") == _channel)
            )
            _kind = "average"
        elif _parts[0] == "DATE" and len(_parts) == 4:
            _, _experiment, _replicate, _channel = _parts
            _piece = acq_df.filter(
                (pl.col("experiment_label") == _experiment)
                & (pl.col("biological_replicate") == _replicate)
                & (pl.col("channel") == _channel)
            )
            _kind = "date"
        else:
            continue
        _pieces.append(_piece.with_columns(
            pl.lit(_option).alias("trace_label"), pl.lit(_kind).alias("trace_type"),
        ))
    _canvas = pl.concat(_pieces, how="diagonal_relaxed") if _pieces else pl.DataFrame()
    if _canvas.is_empty():
        _canvas_chart = (
            alt.Chart(pl.DataFrame({
                "x": [0.0], "y": [0.0], "msg": ["Add traces above to populate this panel."],
            }))
            .mark_text(fontSize=font_px(14, canvas_font))
            .encode(
                x=alt.X("x:Q", axis=None), y=alt.Y("y:Q", axis=None), text="msg:N",
            )
            .properties(width="container", height=400)
        )
        _canvas_table = pl.DataFrame()
    else:
        _base = alt.Chart(_canvas)
        _mark = (
            _base.mark_line(point=True) if AXIS_NUMERIC
            else _base.mark_point(size=90, filled=True)
        )
        _is_average = alt.datum.trace_type == "average"
        _canvas_chart = _mark.encode(
            x=level_x(),
            y=alt.Y("value:Q", title=y_title),
            color=alt.Color(
                "trace_label:N",
                scale=alt.Scale(scheme="tableau10"),
                legend=alt.Legend(labelLimit=700),
            ),
            strokeWidth=alt.condition(_is_average, alt.value(3.8), alt.value(1.8)),
            opacity=alt.condition(_is_average, alt.value(0.95), alt.value(0.45)),
            strokeDash=alt.StrokeDash("trace_label:N"),
            detail=alt.Detail("trace_label:N"),
        ).properties(title="Custom mixed comparison", width="container", height=500)
        _canvas_table = _canvas.select(["trace_label", "channel", "level", "value"]).sort(
            ["trace_label", "level"]
        )
    canvas_panel = mo.vstack([
        mo.md(
            "The canvas starts empty: add average or per-acquisition traces from "
            "any configuration to compare them on one chart."
        ),
        canvas_picker,
        figure(
            _canvas_chart,
            f"canvas_{scope_select.value}_{split_select.value}",
            canvas_font,
        ),
        _canvas_table,
    ])
    return (canvas_panel,)



@app.cell(hide_code=True)
def _(by_cell_type, font_slider, growth_df, mo):
    #: The cell types `growth_significance_multi` pools by (`cell_type_of`),
    #: through the one door `by_cell_type`: the members' `identity_label`,
    #: else `<channel> (role not declared)` for a fluorescence channel, else
    #: the channel (Phase, DIC, or an aggregate written before the identity
    #: columns). One font slider per cell type's Dunnett box plot, made here
    #: and read in the panel.
    dunnett_cell_types = (
        sorted(by_cell_type(growth_df)["channel"].drop_nulls().unique().to_list())
        if not growth_df.is_empty() and "channel" in growth_df.columns else []
    )
    dunnett_fonts = mo.ui.array([font_slider() for _ in dunnett_cell_types])
    return dunnett_cell_types, dunnett_fonts


@app.cell(hide_code=True)
def _(
    AXIS_NUMERIC, alt, axis, by_cell_type, channel_hex, colour_preset, csv_path,
    dunnett_cell_types, dunnett_fonts, figure, font_px, growth_split_df, level_x, metric_dropdown, mo,
    per_acquisition, pl, re, scope_select, split_select, with_analysis_value,
):
    #: EACH DOSE AGAINST LEVEL 0: `growth_significance_multi`'s
    #: Dunnett tables, shown, never recomputed (a reader shows the runner's
    #: verdict). The runner writes them in the RAW view only, per cell type,
    #: into `<study>/<scope>/growth_significance_multi/[<split>/]`.
    #: The boxes are the values it tested: one per acquisition × level × cell
    #: type, the positions averaged (`per_acquisition`), after this notebook's
    #: data-quality, sparse and coupled gates.
    _metric = metric_dropdown.value or "growth_rate_all_windows"
    #: The multi stage's filename token per metric it tests (the two per-window
    #: rates by default, the cell-number rate on request); none for the others.
    _token = {
        "growth_rate": "positive_only",
        "growth_rate_all_windows": "all_windows",
        "growth_rate_cell_number_all_windows": "cell_number",
    }.get(_metric)
    _split = "" if split_select.value == "(unsplit)" else str(split_select.value or "")
# scope-door-exempt: template copy (cannot import io.scopes)
    _scope = scope_select.value or "whole_chamber"
    _blocks = [mo.md(
        "Each dose against the drug-free level, per cell type, pooled over the "
        "study's acquisitions as `growth_significance_multi` pools them. Boxes: "
        "one value per acquisition (its positions averaged), raw rates; above "
        "each dose, the stage's family-wise adjusted p (red = rejected)."
    )]

    def _token_of(cell_type):
        return re.sub(r"[^0-9A-Za-z]+", "_", str(cell_type)).strip("_") or "unnamed"

    def _tables():
        """The Dunnett tables of this scope, split and metric, by cell-type token."""
        if csv_path is None:
            return None
        root = csv_path.parent / _scope / "growth_significance_multi"
        if not root.is_dir():
            return None
        found = {}
        # The study's own tables, then each split folder's: ``*/`` enters a
        # split folder that is a link, where ``rglob`` never does.
        _pattern = f"raw_dunnett_*_{_token}_*.csv"
        for f in sorted([*root.glob(_pattern), *root.glob(f"*/{_pattern}")]):
            rel = f.parent.relative_to(root).parts
            if (rel[-1].lower() if rel else "") != _split.lower():
                continue
            m = re.match(rf"raw_dunnett_(.+?)_{_token}(?:_|$)", f.stem)
            if not m:
                continue
            try:
                found[m.group(1)] = pl.read_csv(f, infer_schema_length=None)
            except Exception:  # noqa: BLE001 - besteffort
                continue
        return found

    if growth_split_df.is_empty():
        _blocks.append(mo.md("*No rows for this scope and split.*"))
    elif not AXIS_NUMERIC:
        _blocks.append(mo.md(
            "_No Dunnett: no drug-free reference on a categorical axis._"))
    elif _token is None:
        _blocks.append(mo.md(
            f"_`growth_significance_multi` tests no `{_metric}`: pick a per-window "
            "rate (or the cell-number rate) as the metric._"))
    else:
        _found = _tables()
        if not _found:
            _blocks.append(mo.md(
                f"_No Dunnett tables under `{_scope}/growth_significance_multi/` "
                f"for split `{split_select.value}` and `{_token}`. Re-run "
                "`friendchip growth-significance-multi` to get Dunnett._"))
        else:
            #: Grouped by CELL TYPE before the positions are averaged, as the
            #: runner collapses them (`_collapse_to_replicates`): a plate whose
            #: positions mix orientations averages each cell type over its own
            #: positions, never one fluorophore's over both.
            #: `channel` is the cell type from here on.
            _vals, _, _ = with_analysis_value(
                by_cell_type(growth_split_df), _metric, False, axis
            )
            _acq = per_acquisition(_vals)
            #: A cell type's colour: its members' identity colour, else its
            #: channel's through the one door (`channel_hex`).
            _fluor = "fluor_channel" if "fluor_channel" in _vals.columns else "channel"
            _channel_of = {}
            for _ct, _ch in _vals.select(
                pl.col("channel").cast(pl.String), pl.col(_fluor).cast(pl.String)
            ).drop_nulls().unique(maintain_order=True).iter_rows():
                _channel_of.setdefault(_ct, _ch)
            _colours = {}
            if "identity_colour" in _vals.columns:
                for _ct, _c in _vals.select(
                    pl.col("channel").cast(pl.String),
                    pl.col("identity_colour").cast(pl.String),
                ).drop_nulls().unique(maintain_order=True).iter_rows():
                    if _c.strip():
                        _colours.setdefault(_ct, _c)
            for _i, _ct in enumerate(dunnett_cell_types):
                _t = _found.get(_token_of(_ct))
                _v = (
                    _acq.filter((pl.col("channel") == _ct)
                                & pl.col("level").is_not_null()
                                & pl.col("value").is_not_null())
                    .select(pl.col("level").cast(pl.Float64), "value",
                            "biological_replicate")
                )
                if _t is None or _t.is_empty() or _v.is_empty():
                    continue
                _lab_col = next(
                    (c for c in _t.columns if c.endswith("_label")), None)
                if _lab_col is None:
                    continue
                _p = _t.select(
                    pl.col(_lab_col).cast(pl.Float64).alias("level"),
                    pl.col("p_adj").cast(pl.Float64),
                    pl.col("reject").cast(pl.String).str.to_lowercase() == "true",
                )
                _lab = (
                    _v.group_by("level").agg(pl.col("value").max().alias("top"))
                    .join(_p, on="level", how="left")
                    .with_columns(
                        pl.struct(["level", "p_adj"]).map_elements(
                            lambda r: "reference" if r["level"] == 0 else (
                                ("***" if r["p_adj"] < 0.001 else "**"
                                 if r["p_adj"] < 0.01 else "*"
                                 if r["p_adj"] < 0.05 else "ns")
                                + f" p={r['p_adj']:.2g}"
                                if r["p_adj"] is not None else ""),
                            return_dtype=pl.String,
                        ).alias("label"),
                        pl.col("reject").fill_null(False),
                    )
                )
                _font = dunnett_fonts[_i]
                #: The picker's table first, so a type draws one colour on
                #: every tab; a type it does not list (another configuration's)
                #: falls back to its identity colour, then its channel's.
                _colour = alt.value(
                    colour_preset[_ct]["color"]
                    if isinstance(colour_preset, dict) and _ct in colour_preset
                    else _colours.get(_ct)
                    or channel_hex(_channel_of.get(_ct, _ct), colour_preset)
                )
                _chart = alt.layer(
                    alt.Chart(_v).mark_boxplot(size=18, orient="vertical", opacity=0.6)
                    .encode(x=level_x(), y=alt.Y("value:Q", title=f"{_metric} (h⁻¹)",
                                                  scale=alt.Scale(zero=False)),
                            color=_colour),
                    alt.Chart(_v).mark_point(filled=True, size=40, opacity=0.8)
                    .encode(x=level_x(), y="value:Q", color=_colour,
                            tooltip=["biological_replicate", "level", "value"]),
                    alt.Chart(_lab).mark_text(dy=-12, fontSize=font_px(11, _font))
                    .encode(
                        x=level_x(), y="top:Q", text="label:N",
                        color=alt.condition(alt.datum.reject, alt.value("#c0392b"),
                                            alt.value("gray")),
                    ),
                ).properties(
                    title=f"{_ct}: each dose against level 0 (Dunnett, "
                          f"{_v['biological_replicate'].n_unique()} acquisitions)",
                    width="container", height=320,
                )
                _blocks.append(figure(
                    _chart,
                    f"dunnett_{_token_of(_ct)}_{_token}_{_scope}_{split_select.value}",
                    _font,
                ))
                _blocks.append(mo.ui.table(_t, selection=None))
            if len(_blocks) == 1:
                _blocks.append(mo.md(
                    "_The Dunnett tables found name no cell type in view._"))
    dunnett_panel = mo.vstack(_blocks)
    return (dunnett_panel,)


# ─── Growth rate over time, splits stitched ────────────────────────
@app.cell(hide_code=True)
def _(pl):
    def late_starters(starts, rep_col):
        """A copy of `study_explore.py`'s: ``({(acquisition, split)}, note)``
        for the acquisitions whose first imaged split is not the study's first
        (by each split's median start); that split began before imaging, by a
        time no setting records, so the split clock does not align it."""
        if starts is None or starts.is_empty():
            return set(), ""
        order = (
            starts.group_by("split").agg(pl.col("start_h").median().alias("_m"))
            .sort("_m")["split"].to_list()
        )
        if len(order) < 2:
            return set(), ""
        late, said = set(), []
        firsts = starts.sort("start_h").group_by(rep_col, maintain_order=True).first()
        for r in firsts.iter_rows(named=True):
            if r["split"] != order[0]:
                missing = order[:order.index(r["split"])]
                late.add((str(r[rep_col]), str(r["split"])))
                said.append(
                    f"{r[rep_col]} (first imaged in {r['split']}, without "
                    f"{', '.join(missing)})"
                )
        if not said:
            return set(), ""
        return late, (
            "_**Imaged from a later medium on:** " + "; ".join(sorted(said))
            + ". That split began before the first frame, by a time the "
            "records do not give, so on the split clock it is not aligned by "
            "time in that medium: there it keeps only its faint trace and stays "
            "out of the means. On the imaging clock it sits where it was imaged._"
        )

    return (late_starters,)


@app.cell(hide_code=True)
def _(csv_path, pl):
    #: `friendchip aggregate` writes the whole chamber's growth time course
    #: beside the CSV: one row per acquisition x position x channel x split x
    #: metric x frame, with `hours` on the acquisition's own clock.
    _p = csv_path.parent / "unified_growth_time.parquet" if csv_path is not None else None
    time_all = (
        pl.read_parquet(_p) if _p is not None and _p.is_file() else pl.DataFrame()
    )
    return (time_all,)


@app.cell(hide_code=True)
def _(mo):
    #: The panel's own controls, made here and read in the panel's cells.
    gtime_axis_select = mo.ui.dropdown(
        options={
            "Real time (h since imaging began)": "hours",
            "Real time (h since the split's first measured frame)": "split_hours",
            "Frame number": "frame",
        },
        value="Real time (h since imaging began)", label="x axis",
    )
    gtime_stitch_toggle = mo.ui.checkbox(
        value=True, label="Stitch the splits on one axis",
    )
    return gtime_axis_select, gtime_stitch_toggle


@app.cell(hide_code=True)
def _(gtime_axis_select, mo):
    #: The bin, in the axis's own unit, so it is re-made when the axis changes.
    _hours = gtime_axis_select.value != "frame"
    _opts = (
        {"0.25 h": 0.25, "0.5 h": 0.5, "1 h": 1.0, "2 h": 2.0} if _hours
        else {"1 frame": 1.0, "2 frames": 2.0, "5 frames": 5.0, "10 frames": 10.0}
    )
    gtime_bin_select = mo.ui.dropdown(
        options=_opts, value="1 h" if _hours else "10 frames", label="Bin",
    )
    return (gtime_bin_select,)


@app.cell(hide_code=True)
def _(
    by_cell_type, chosen_channels, chosen_experiment, growth_df, growth_trusted_df,
    group_level_text, gtime_axis_select, gtime_bin_select, gtime_stitch_toggle,
    metric_dropdown, pl, scope_select, split_select, time_all,
):
    #: One row per acquisition x channel x split x level x POSITION x bin. The
    #: time course carries no gate of its own: a row is KEPT only where the
    #: gated growth table (`growth_df`: the data-quality, sparse, coupled and
    #: declared gates, at the sidebar's door) kept that acquisition x position x
    #: channel x split, so this panel leaves out exactly what the Growth tab
    #: does. The whole chamber only: the aggregate writes no interface course.
    gtime_whole = scope_select.value == "whole_chamber"  # scope-door-exempt: template copy
    gtime_metrics = (
        set(time_all["metric"].drop_nulls().unique().to_list())
        if "metric" in time_all.columns else set()
    )
    _stitch = gtime_stitch_toggle.value
    _clock = gtime_axis_select.value
    if _clock == "split_hours" and _stitch:
        _clock = "hours"
    _w = float(gtime_bin_select.value)
    _keys = ["date", "microscope", "position", "channel", "split_label"]

    def _keyed(frame):
        # A position may come back "1" or "1.0" depending on the reader.
        return frame.with_columns(
            pl.col("position").cast(pl.Float64, strict=False).cast(pl.Int64),
        ).with_columns(
            [pl.col(c).cast(pl.String).fill_null("") for c in _keys]
        )

    if (
        time_all.is_empty() or growth_df.is_empty() or not gtime_whole
        or metric_dropdown.value not in gtime_metrics or chosen_experiment is None
    ):
        gtime_rows = pl.DataFrame()
        gtime_split_starts = pl.DataFrame()
        gtime_untimed = pl.DataFrame()
    else:
        def _chosen(frame):
            # The picker's values are CELL TYPES where the aggregate carries
            # identity (`by_cell_type`); the time course is keyed by fluorophore.
            # So: select by cell type, join on the fluorophore, and carry the
            # cell type as `_cell_type` to group by.
            typed = by_cell_type(
                frame.filter(pl.col("experiment_label") == chosen_experiment)
            )
            if "fluor_channel" in typed.columns:
                typed = typed.rename({"channel": "_cell_type"}).rename(
                    {"fluor_channel": "channel"}
                )
            else:
                typed = typed.with_columns(pl.col("channel").alias("_cell_type"))
            return typed.filter(pl.col("_cell_type").is_in(list(chosen_channels)))

        _kept = _keyed(_chosen(growth_df)).select(
            _keys + ["experiment_label", "biological_replicate", "_cell_type"]
        ).unique(_keys)
        _t = _keyed(time_all.filter(pl.col("metric") == metric_dropdown.value))
        # Where each acquisition's splits begin, before the split filter: the
        # late-start check needs every split (`late_starters`). From the rows
        # data quality keeps, NOT the gated ones, as `study_explore.py`: a split
        # the sparse, coupled or declared gate emptied still began when it
        # began, so the next one is not the acquisition's first.
        _pos_keys = ["date", "microscope", "position", "channel"]
        _trusted = _keyed(_chosen(growth_trusted_df)).select(
            _pos_keys + ["biological_replicate"]
        ).unique(_pos_keys)
        gtime_split_starts = (
            _t.join(_trusted, on=_pos_keys, how="inner")
            .group_by(["biological_replicate", "split_label"])
            .agg(pl.col("hours").cast(pl.Float64).min().alias("start_h"))
            .rename({"split_label": "split"})
        )
        if not _stitch:
            _want = "" if split_select.value == "(unsplit)" else str(split_select.value)
            _t = _t.filter(pl.col("split_label") == _want)
        # From here `channel` is the cell type, as on every other tab.
        _t = _t.join(_kept, on=_keys, how="inner").drop("channel").rename(
            {"_cell_type": "channel"}
        ).with_columns(
            (
                pl.col("hours")
                - pl.col("hours").min().over(["biological_replicate", "split_label"])
            ).alias("split_hours")
        )
        # Spelt as the stages spell it: a stored `12.0` is `12`.
        _level = pl.col("level").cast(pl.String).map_elements(
            group_level_text, return_dtype=pl.String, skip_nulls=True)
        # A position with no recorded frame times whose member's configured frame
        # interval is no interval has no hours (`growth_time_clock`):
        # it cannot sit on an hours axis, so it is named under the chart, never
        # dropped unsaid, and the frame axis still draws it.
        gtime_untimed = (
            _t.filter(
                pl.col("hours").is_null() & pl.col("mean_growth_rate").is_not_null()
            )
            .select(
                "biological_replicate", "position", _level
            )
            .unique()
            if _clock != "frame" else pl.DataFrame()
        )
        _x = pl.col(_clock).cast(pl.Float64)
        _bin = (_x / _w).floor() * _w + (_w / 2 if _clock != "frame" else 0.0)
        gtime_rows = (
            _t.filter(_x.is_not_null() & pl.col("mean_growth_rate").is_not_null())
            .with_columns(
                _bin.alias("x"),
                _level,
                pl.col("split_label").alias("split"),
            )
            .group_by([
                "biological_replicate", "channel", "split", "position", "level",
                "time_source", "x",
            ])
            .agg(pl.col("mean_growth_rate").cast(pl.Float64).mean().alias("value"))
        )
    return gtime_metrics, gtime_rows, gtime_split_starts, gtime_untimed, gtime_whole


@app.cell(hide_code=True)
def _(gtime_rows, mo):
    #: The levels drawn — all by default.
    _levels = (
        sorted({str(v) for v in gtime_rows["level"].to_list() if v is not None})
        if not gtime_rows.is_empty() else []
    )
    gtime_level_select = mo.ui.multiselect(
        options=_levels, value=_levels, label="Levels",
    )
    return (gtime_level_select,)


@app.cell(hide_code=True)
def _(
    AXIS_SHORT, alt, cell_type_legend, channel_hex, chosen_experiment,
    colour_preset, figure, gtime_axis_select, gtime_bin_select, gtime_font,
    gtime_level_select, gtime_metrics, gtime_rows, gtime_split_starts,
    gtime_stitch_toggle, gtime_untimed, gtime_whole, late_starters,
    metric_dropdown, mo, pl, position_name, split_select, time_all,
):
    #: Two-sided 95% t quantiles by degrees of freedom; 1.96 past 30.
    _T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
             7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179,
             13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101,
             19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064,
             25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042}
    #: Rows the chart may inline (~0.5 kB each, escaped into the page), to
    #: keep the tab light for the browser.
    _ROW_BUDGET = 5000
    _stitch = gtime_stitch_toggle.value
    _clock = gtime_axis_select.value
    _notes: list[str] = []
    if _clock == "split_hours" and _stitch:
        _clock = "hours"
        _notes.append(
            "_Stitched, every split would start at 0 h on top of the others, so "
            "the axis keeps each acquisition's own clock. Untick stitching to count "
            "from each split's first measured frame._"
        )
    _hours = _clock != "frame"
    _w = float(gtime_bin_select.value)
    _unit = "h" if _hours else "frames"
    _metric = metric_dropdown.value
    _untimed = (
        gtime_untimed.filter(
            pl.col("level").is_in([str(v) for v in gtime_level_select.value])
        )
        if _hours and not gtime_untimed.is_empty() else pl.DataFrame()
    )
    if not _untimed.is_empty():
        _where_untimed: dict = {}
        for _rep, _pos in (
            _untimed.select("biological_replicate", "position").unique()
            .sort(["biological_replicate", "position"]).iter_rows()
        ):
            _where_untimed.setdefault(str(_rep), []).append(
                position_name(_pos) if _pos is not None else "?"
            )
        _notes.append(
            "_**Left off this axis, with no hours:** "
            + "; ".join(f"{r} ({', '.join(ps)})" for r, ps in _where_untimed.items())
            + ". These positions have no recorded frame times "
            "(`Tiff/_frame_times.json`), and their member's configured frame "
            "interval (`growth_analysis.time_between_images_min`) is no number of "
            "minutes, so nothing places them in time. The frame axis draws them._"
        )
    if time_all.is_empty():
        gtime_chart = mo.callout(mo.md(
            "**No `unified_growth_time.parquet` beside the CSV.** It was "
            "aggregated by an older FriendChip, without the growth time course. Re-run "
            "`friendchip aggregate --study <dir>`; the members' existing "
            "`growth_time_analysis` output is enough."
        ), kind="warn")
    elif not gtime_whole:
        gtime_chart = mo.md(
            "_The time course is the whole chamber's: pick **whole chamber** as "
            "the analysis scope in the sidebar._"
        )
    elif _metric not in gtime_metrics:
        gtime_chart = mo.md(
            f"_No time course for `{_metric}`: `growth_time_analysis` writes "
            + (", ".join(f"`{m}`" for m in sorted(gtime_metrics)) or "none")
            + ". Pick one of those as the growth metric in the sidebar._"
        )
    elif gtime_rows.is_empty():
        gtime_chart = mo.md("*Nothing matches the current selection.*")
    else:
        _d = gtime_rows.filter(pl.col("level").is_in(list(gtime_level_select.value)))
        if _d.is_empty():
            gtime_chart = mo.md("_Nothing for that combination._")
        else:
            # SPLIT is a key at every step: a stitched axis puts the splits side
            # by side, it never averages across a medium switch. Positions are
            # technical replicates: one value per ACQUISITION first, then the
            # mean and 95% CI across acquisitions.
            _rep_keys = ["channel", "level", "split", "biological_replicate"]
            _agg_keys = ["channel", "level", "split"]
            _by_rep = _d.group_by(_rep_keys + ["x"]).agg(
                pl.col("value").mean().alias("value"))
            # An acquisition imaged from a later medium on: named on every
            # clock, out of the means on the split clock (`late_starters`).
            _late, _late_text = late_starters(gtime_split_starts, "biological_replicate")
            if _late_text:
                _notes.append(_late_text)
            _mean_src = _by_rep
            if _clock == "split_hours" and _late:
                _mean_src = _by_rep.join(
                    pl.DataFrame(sorted(_late), schema=["biological_replicate", "split"],
                                 orient="row"),
                    on=["biological_replicate", "split"], how="anti",
                )
            _agg = (
                _mean_src.group_by(_agg_keys + ["x"])
                .agg(
                    pl.col("value").mean().alias("mean"),
                    pl.col("value").std().alias("sd"),
                    pl.len().alias("n_acquisitions"),
                )
                .with_columns(
                    pl.col("n_acquisitions").map_elements(
                        lambda n: _T975.get(int(n) - 1, 1.96) if n > 1 else None,
                        return_dtype=pl.Float64,
                    ).alias("_t")
                )
                .with_columns(
                    (pl.col("_t") * pl.col("sd") / pl.col("n_acquisitions").sqrt())
                    .alias("ci95")
                )
                .with_columns(
                    (pl.col("mean") - pl.col("ci95").fill_null(0)).alias("lo"),
                    (pl.col("mean") + pl.col("ci95").fill_null(0)).alias("hi"),
                )
                .drop("_t", "sd")
            )
            # A bin resting on ONE acquisition is that acquisition, not a mean.
            _n_acq = _by_rep["biological_replicate"].n_unique()
            if _n_acq > 1:
                _alone = _agg.filter(pl.col("n_acquisitions") < 2)
                _agg = _agg.filter(pl.col("n_acquisitions") >= 2)
                if _alone.height:
                    _notes.append(
                        f"_{_alone.height} bin(s) rest on one acquisition (a split "
                        "that starts earlier or ends later there): they show only "
                        "that acquisition's faint trace, not a mean._"
                    )

            # GAPS: a new segment wherever two consecutive bins of one trace are
            # more than a bin apart, so a line never bridges unmeasured time.
            def _segments(df, keys):
                return df.sort(keys + ["x"]).with_columns(
                    (pl.col("x").diff().fill_null(0) > 1.5 * _w)
                    .cast(pl.Int32).cum_sum().over(keys).alias("segment")
                )

            _by_rep = _segments(_by_rep, _rep_keys)
            _agg = _segments(_agg, _agg_keys)
            _starts = _by_rep.group_by(["biological_replicate", "split"]).agg(
                pl.col("x").min().alias("start"), pl.col("x").max().alias("end"))
            _spans = (
                _starts.group_by("split")
                .agg(
                    pl.col("start").min().alias("x"),
                    pl.col("end").max().alias("x2"),
                    (pl.col("start").max() - pl.col("start").min()).alias("spread"),
                    # The ORDER is the typical start, not the earliest.
                    pl.col("start").median().alias("_order"),
                )
                .sort("_order")
            )
            _order = _spans["split"].to_list()
            if _stitch and any(
                nxt < prev for prev, nxt in zip(
                    _spans["x2"].to_list()[:-1], _spans["x"].to_list()[1:],
                    strict=False,
                )
            ):
                _notes.append(
                    "_**Splits overlap on this axis**: the acquisitions switch "
                    "medium at different times, so one split's late bins and the "
                    "next one's early bins share an x. They are still separate "
                    "means (hover for the split)._"
                )
            _moved = _spans.filter(pl.col("spread") > _w)
            if _moved.height:
                _notes.append(
                    "_A split's first bin differs between acquisitions by up to "
                    + ", ".join(f"{r['spread']:g} {_unit} ({r['split']})"
                                for r in _moved.iter_rows(named=True))
                    + ": a mean at one x there pools acquisitions at different "
                    "times in that medium._"
                )
            if not _hours and _n_acq > 1:
                _notes.append(
                    "_Frame numbers are each acquisition's own: where intervals "
                    "differ, one frame is a different time._"
                )
            _constant = sorted({
                str(r) for r in _d.filter(pl.col("time_source") == "constant")
                ["biological_replicate"].to_list()
            }) if _hours else []
            if _constant:
                _notes.append(
                    f"_{len(_constant)} acquisition(s) have no recorded frame times "
                    "(`Tiff/_frame_times.json`), so their hours are frame × the "
                    f"configured interval: {', '.join(_constant)}._"
                )

            def _lvl_sort(v):
                try:
                    return (0, float(v))
                except ValueError:
                    return (1, str(v))
            _levels = sorted(_d["level"].unique().to_list(), key=_lvl_sort)
            _bands = (
                pl.concat([
                    _spans.select(["split", "x", "x2"]).with_columns(
                        pl.lit(lv).alias("level"))
                    for lv in _levels
                ]).with_columns(
                    ((pl.col("x") + pl.col("x2")) / 2).alias("xmid"),
                    pl.lit("band").alias("layer"),
                )
                if _stitch else None
            )
            _all = pl.concat(
                [
                    _by_rep.rename({"value": "y"}).with_columns(
                        pl.lit("acq").alias("layer")),
                    _agg.rename({"mean": "y"}).with_columns(
                        pl.lit("mean").alias("layer")),
                ] + ([_bands] if _bands is not None else []),
                how="diagonal_relaxed",
            ).with_columns(pl.col(pl.Float64).round(4))
            _show_acq = True
            if _all.height > _ROW_BUDGET:
                _all = _all.filter(pl.col("layer") != "acq")
                _show_acq = False
                _notes.append(
                    "_At this bin there are too many points to draw every "
                    "acquisition's trace on the page; a coarser bin brings them "
                    "back._"
                )
            _domain = sorted(_d["channel"].unique().to_list())
            _colour = alt.Color(
                "channel:N",
                scale=alt.Scale(
                    domain=_domain,
                    range=[channel_hex(c, colour_preset) for c in _domain],
                ),
                legend=cell_type_legend(colour_preset),
            )
            _x = alt.X(
                "x:Q",
                title={"hours": "h since imaging began",
                       "split_hours": "h since the split's first measured frame",
                       "frame": "Frame"}[_clock],
                scale=alt.Scale(zero=False, nice=False),
            )
            _y_title = f"{_metric} (h⁻¹)"
            _y = alt.Y("y:Q", title=_y_title)
            _layers = []
            if _bands is not None:
                _layers.append(
                    alt.Chart().transform_filter(alt.datum.layer == "band")
                    .mark_rect(color="#888888", opacity=0.08)
                    .encode(x=_x, x2="x2:Q")
                )
                _layers.append(
                    alt.Chart().transform_filter(alt.datum.layer == "band")
                    .mark_text(baseline="top", dy=4, color="#888888", fontSize=11)
                    .encode(x="xmid:Q", y=alt.value(0), text="split:N")
                )
            if _show_acq:
                _layers.append(
                    alt.Chart().transform_filter(alt.datum.layer == "acq")
                    .mark_line(strokeWidth=1, opacity=0.3)
                    .encode(
                        x=_x, y=_y, color=_colour,
                        detail=alt.Detail(["biological_replicate:N", "split:N",
                                           "segment:N"]),
                        tooltip=["channel", "biological_replicate", "level", "split",
                                 alt.Tooltip("x:Q", title=_unit),
                                 alt.Tooltip("y:Q", title="value")],
                    )
                )
            _mean_det = alt.Detail(["split:N", "segment:N"])
            _layers.append(
                alt.Chart().transform_filter(alt.datum.layer == "mean")
                .mark_errorbar().encode(
                    x=_x, y=alt.Y("lo:Q", title=_y_title), y2="hi:Q",
                    color=_colour, detail=_mean_det,
                )
            )
            _layers.append(
                alt.Chart().transform_filter(alt.datum.layer == "mean")
                .mark_line(point=alt.OverlayMarkDef(size=18), strokeWidth=2.2)
                .encode(
                    x=_x, y=_y, color=_colour, detail=_mean_det,
                    tooltip=["channel", "level", "split", "ci95", "n_acquisitions",
                             alt.Tooltip("x:Q", title=_unit),
                             alt.Tooltip("y:Q", title="mean")],
                )
            )
            _where = (
                "the splits stitched in order (" + " → ".join(_order) + ")"
                if _stitch else f"split {split_select.value}"
            )
            gtime_chart = mo.md(
                f"_{_all.height} points at a {_w:g} {_unit} bin are more than the "
                "page can carry: pick a coarser bin or fewer levels._"
            ) if _all.height > _ROW_BUDGET else figure(
                alt.layer(*_layers, data=_all)
                .properties(width=820, height=300 if len(_levels) == 1 else 200)
                .facet(row=alt.Row("level:N", sort=_levels, title=AXIS_SHORT))
                .resolve_scale(y="shared")
                .properties(title=alt.TitleParams(
                    f"{chosen_experiment}: growth rate over time — the mean of up "
                    f"to {_n_acq} acquisition(s) (± 95% CI across acquisitions)",
                    subtitle=f"{_metric}; {_where}; {_w:g} {_unit} bins; lines "
                             "break where nothing was measured",
                )),
                f"growth_over_time_{_metric}_"
                + ("stitched" if _stitch else str(split_select.value)),
                gtime_font,
            )
    gtime_panel = mo.vstack([
        mo.md("""
        The whole chamber's mean growth rate frame by frame, for the sidebar's
        configuration, cell types and metric. The bold line is the mean across
        acquisitions with a 95% CI. The faint lines are the acquisitions, each
        averaged over its positions.

        Chambers the Growth tab leaves out are left out here too. Every split
        keeps its own line, also stitched.
        """),
        mo.hstack([gtime_axis_select, gtime_bin_select, gtime_stitch_toggle],
                  justify="start", align="center"),
        gtime_level_select,
        gtime_chart,
        *[mo.md(n) for n in _notes],
    ])
    return (gtime_panel,)


@app.cell(hide_code=True)
def _(
    canvas_panel, dunnett_panel, get_tab, greulich_panel, growth_panel,
    gtime_panel, mo, overview_panel, set_tab,
):
    #: One tab per panel beside the sidebar of controls; the open tab is
    #: remembered in `get_tab`/`set_tab`, and only the open tab is serialised.
    panel_tabs = mo.ui.tabs(
        {
            "Overview": overview_panel,
            "Growth": growth_panel,
            "Growth over time": gtime_panel,
            "Dose–response fit": greulich_panel,
            "Canvas": canvas_panel,
            "Dunnett": dunnett_panel,
        },
        value=get_tab(),
        on_change=set_tab,
        lazy=True,
    )
    panel_tabs
    return


if __name__ == "__main__":
    app.run()
