# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "altair",
#     "marimo",
#     "numpy",
#     "pillow",
#     "polars",
#     "scipy",
#     "tifffile",
#     "vl-convert-python",
#     "wigglystuff",
# ]
# ///
# Inline PEP 723 metadata so this notebook is self-provisioning: FriendChip no longer
# ships a `marimo` Pixi env, so marimo is expected to be a global tool (e.g.
# `uv tool install marimo`). Run it with --sandbox and uv builds an ephemeral env from
# the list above:
#
#     marimo edit --sandbox explore.py
#
# Any other marimo opens it too: run all cells, and the editor offers to install
# every package above that is missing.
#
# Keep this list in sync with the imports in the cells below — an import that is not
# listed here will fail under --sandbox even though it works in a fat local env.
#
# Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan): an interactive
# growth explorer for one experiment, with per-channel Greulich dose-response fits.
# Written for FriendChip from a behaviour specification; see THIRD_PARTY_NOTICES in
# the FriendChip repository.

import marimo

__generated_with = "0.23.9"
app = marimo.App(width="full")


@app.cell
def _():
    import marimo as mo

    return (mo,)


@app.cell(hide_code=True)
def _():
    import json
    import re
    import warnings
    from pathlib import Path

    import altair as alt
    import numpy as np
    import polars as pl
    from scipy.optimize import OptimizeWarning, curve_fit

    warnings.filterwarnings("ignore", category=RuntimeWarning)
    warnings.filterwarnings("ignore", category=OptimizeWarning)

    return Path, alt, curve_fit, json, np, pl, re


# ─── The packages one tab needs ───────────────────────────────────
@app.cell(hide_code=True)
def _():
    # Imported at the top of a cell, never inside a function: marimo offers to
    # install only what it sees a cell import. Guarded, so a marimo without them
    # loses the Spatial tab and nothing else.
    try:
        import tifffile
        from PIL import Image
        from wigglystuff import PlaySlider

        spatial_missing = ""
    except ImportError as _exc:
        tifffile = Image = PlaySlider = None
        spatial_missing = str(_exc)
    return Image, PlaySlider, spatial_missing, tifffile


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
        "tifffile": ("tifffile", "tifffile"),
        "PIL": ("PIL", "pillow"),
        "wigglystuff": ("wigglystuff", "wigglystuff"),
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
def _(font_slider):
    # One font slider per figure, each read by its own figure's
    # cell, so moving one redraws that figure alone.
    ridge_font = font_slider()
    dose_font = font_slider()
    track_font = font_slider()
    stats_font = font_slider()
    radius_font = font_slider()
    partner_font = font_slider()
    single_cell_font = font_slider()
    interaction_font = font_slider()
    emission_font = font_slider()
    selection_font = font_slider()
    landscape_font = font_slider()
    gtime_font = font_slider()
    depth_corr_font = font_slider()
    depth_profile_font = font_slider()
    partner_effect_font = font_slider()
    #: growth_analysis's per-split figures, read here.
    box_font = font_slider()
    agreement_font = font_slider()
    cell_number_font = font_slider()
    window_font = font_slider()
    return (
        agreement_font,
        box_font,
        cell_number_font,
        depth_corr_font,
        depth_profile_font,
        dose_font,
        emission_font,
        gtime_font,
        interaction_font,
        landscape_font,
        partner_effect_font,
        partner_font,
        radius_font,
        ridge_font,
        selection_font,
        single_cell_font,
        stats_font,
        track_font,
        window_font,
    )


@app.cell(hide_code=True)
def _(scope_select, split_select):
    def figure_name(*parts, scoped=False):
        """A figure's download stem: what it is, its scope, then its split.

        `scoped` for a figure drawn from the sidebar's analysis scope; every
        other figure here reads the whole chamber.
        """
        # scope-door-exempt: template copy (cannot import io.scopes)
        scope = scope_select.value if scoped else "whole_chamber"
        return "_".join(
            str(p) for p in (*parts, scope, split_select.value)
            if p not in (None, "")
        )

    return (figure_name,)


@app.cell(hide_code=True)
def _(
    experiment_cell_groups, experiment_path, font_slider, growth_df, json, mo,
    position_number,
):
    #: One font slider per group's Dunnett box plot, in group
    #: order; the Statistics cell reads them, so they are made here. A group is
    #: the runner's (`experiment_cell_groups`): the channel, or on a plate
    #: mixing orientations `<channel>-<CellType>`, which names its Dunnett
    #: table. The identity record is the one `growth_analysis`
    #: writes.
    try:
        _rp = (experiment_path / "Growth_rates_analysis" / "cell_identity.json"
               if experiment_path is not None else None)
        _record = (json.loads(_rp.read_text(encoding="utf-8"))
                   if _rp is not None and _rp.is_file() else None)
    except (OSError, ValueError):
        _record = None
    dunnett_identity = _record
    dunnett_channels = (
        sorted(str(c) for c in experiment_cell_groups(growth_df, _record, position_number)
               ["cell_group"].drop_nulls().unique().to_list())
        if {"channel", "position"} <= set(growth_df.columns) else []
    )
    dunnett_fonts = mo.ui.array([font_slider() for _ in dunnett_channels])
    return dunnett_channels, dunnett_fonts, dunnett_identity


# ─── Shared helpers ──────────────────────────────────────────────────────────
@app.cell(hide_code=True)
def _(alt, curve_fit, json, np, pl, re):
    #: COLOUR FOLLOWS IDENTITY, never the fluorophore:
    #: purple is the prototroph, yellow the auxotroph (the first by
    #: strain name when there are two), indigo the second auxotroph, whichever
    #: channel carries them; a channel whose role the sheet does not declare
    #: keeps the fluorophore's green/red. The preset is READ from the experiment
    #: (`colour_preset`, below), never picked by the reader. Copies of
    #: `_helpers/scope._get_channel_metadata` — `PresetColoursHaveOneSourceTests`
    #: holds every table to it. Phase beside the strains is the chamber average,
    #: the runners' mid grey (`PHASE_COLOUR`): black made a growth box plot a
    #: solid rectangle with its median invisible (`PhaseIsDrawnAsTheRunnersDrawItTests`).
    CHANNEL_COLORS = {
        "ProtAux": {"GFP": "#800080", "mCherry": "#B3B300", "Phase": "#7F7F7F"},  # identity-door: parity copy of scope's preset colours
        "AuxProt": {"GFP": "#B3B300", "mCherry": "#800080", "Phase": "#7F7F7F"},  # identity-door: parity copy of scope's preset colours
        "AuxAux": {"GFP": "#4D4DB3", "mCherry": "#B3B300", "Phase": "#7F7F7F"},  # identity-door: parity copy of scope's preset colours
        "AuxAuxSwapped": {"GFP": "#B3B300", "mCherry": "#4D4DB3", "Phase": "#7F7F7F"},  # identity-door: parity copy of scope's preset colours
        "default": {"GFP": "#00FF00", "mCherry": "#FF0000", "Phase": "#7F7F7F"},  # identity-door: parity copy of scope's preset colours
    }
    #: The cell type each preset names on each channel (the same table's labels).
    CELL_TYPES = {
        "ProtAux": {"GFP": "Prototroph", "mCherry": "Auxotroph"},  # role-hardcoded: parity copy of scope's preset labels
        "AuxProt": {"GFP": "Auxotroph", "mCherry": "Prototroph"},  # role-hardcoded: parity copy of scope's preset labels
        "AuxAux": {"GFP": "Auxotroph 2", "mCherry": "Auxotroph 1"},  # role-hardcoded: parity copy of scope's preset labels
        "AuxAuxSwapped": {"GFP": "Auxotroph 1", "mCherry": "Auxotroph 2"},  # role-hardcoded: parity copy of scope's preset labels
    }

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

    #: Phase drawn as the cells themselves on an experiment with no fluorescence
    #: channel: a copy of `_helpers.scope.PHASE_CELLS_COLOUR`, held to it by
    #: `PhaseIsDrawnAsTheRunnersDrawItTests`.
    PHASE_CELLS_COLOUR = "#6FA8DC"

    def phase_is_the_cells(channels):
        """Is Phase the cells: the only channel the growth table holds? Then the
        runners draw it in the cells' colour, not the chamber average's grey."""
        return {str(c).lower() for c in channels if c is not None} == {"phase"}

    #: The CSS named colours the runners' colour parser reads, a copy of
    #: `_helpers.colour._NAMED_COLOURS` (this file cannot import FriendChip),
    #: held to it by `PhaseIsDrawnAsTheRunnersDrawItTests`.
    CSS_NAMED_COLOURS = {
        "aliceblue": "#f0f8ff", "antiquewhite": "#faebd7", "aqua": "#00ffff",
        "aquamarine": "#7fffd4", "azure": "#f0ffff", "beige": "#f5f5dc",
        "bisque": "#ffe4c4", "black": "#000000", "blanchedalmond": "#ffebcd",
        "blue": "#0000ff", "blueviolet": "#8a2be2", "brown": "#a52a2a",
        "burlywood": "#deb887", "cadetblue": "#5f9ea0", "chartreuse": "#7fff00",
        "chocolate": "#d2691e", "coral": "#ff7f50", "cornflowerblue": "#6495ed",
        "cornsilk": "#fff8dc", "crimson": "#dc143c", "cyan": "#00ffff",
        "darkblue": "#00008b", "darkcyan": "#008b8b", "darkgoldenrod": "#b8860b",
        "darkgray": "#a9a9a9", "darkgreen": "#006400", "darkgrey": "#a9a9a9",
        "darkkhaki": "#bdb76b", "darkmagenta": "#8b008b", "darkolivegreen": "#556b2f",
        "darkorange": "#ff8c00", "darkorchid": "#9932cc", "darkred": "#8b0000",
        "darksalmon": "#e9967a", "darkseagreen": "#8fbc8f", "darkslateblue": "#483d8b",
        "darkslategray": "#2f4f4f", "darkslategrey": "#2f4f4f",
        "darkturquoise": "#00ced1", "darkviolet": "#9400d3", "deeppink": "#ff1493",
        "deepskyblue": "#00bfff", "dimgray": "#696969", "dimgrey": "#696969",
        "dodgerblue": "#1e90ff", "firebrick": "#b22222", "floralwhite": "#fffaf0",
        "forestgreen": "#228b22", "fuchsia": "#ff00ff", "gainsboro": "#dcdcdc",
        "ghostwhite": "#f8f8ff", "gold": "#ffd700", "goldenrod": "#daa520",
        "gray": "#808080", "green": "#008000", "greenyellow": "#adff2f",
        "grey": "#808080", "honeydew": "#f0fff0", "hotpink": "#ff69b4",
        "indianred": "#cd5c5c", "indigo": "#4b0082", "ivory": "#fffff0",
        "khaki": "#f0e68c", "lavender": "#e6e6fa", "lavenderblush": "#fff0f5",
        "lawngreen": "#7cfc00", "lemonchiffon": "#fffacd", "lightblue": "#add8e6",
        "lightcoral": "#f08080", "lightcyan": "#e0ffff",
        "lightgoldenrodyellow": "#fafad2", "lightgray": "#d3d3d3",
        "lightgreen": "#90ee90", "lightgrey": "#d3d3d3", "lightpink": "#ffb6c1",
        "lightsalmon": "#ffa07a", "lightseagreen": "#20b2aa", "lightskyblue": "#87cefa",
        "lightslategray": "#778899", "lightslategrey": "#778899",
        "lightsteelblue": "#b0c4de", "lightyellow": "#ffffe0", "lime": "#00ff00",
        "limegreen": "#32cd32", "linen": "#faf0e6", "magenta": "#ff00ff",
        "maroon": "#800000", "mediumaquamarine": "#66cdaa", "mediumblue": "#0000cd",
        "mediumorchid": "#ba55d3", "mediumpurple": "#9370db",
        "mediumseagreen": "#3cb371", "mediumslateblue": "#7b68ee",
        "mediumspringgreen": "#00fa9a", "mediumturquoise": "#48d1cc",
        "mediumvioletred": "#c71585", "midnightblue": "#191970", "mintcream": "#f5fffa",
        "mistyrose": "#ffe4e1", "moccasin": "#ffe4b5", "navajowhite": "#ffdead",
        "navy": "#000080", "oldlace": "#fdf5e6", "olive": "#808000",
        "olivedrab": "#6b8e23", "orange": "#ffa500", "orangered": "#ff4500",
        "orchid": "#da70d6", "palegoldenrod": "#eee8aa", "palegreen": "#98fb98",
        "paleturquoise": "#afeeee", "palevioletred": "#db7093", "papayawhip": "#ffefd5",
        "peachpuff": "#ffdab9", "peru": "#cd853f", "pink": "#ffc0cb", "plum": "#dda0dd",
        "powderblue": "#b0e0e6", "purple": "#800080", "rebeccapurple": "#663399",
        "red": "#ff0000", "rosybrown": "#bc8f8f", "royalblue": "#4169e1",
        "saddlebrown": "#8b4513", "salmon": "#fa8072", "sandybrown": "#f4a460",
        "seagreen": "#2e8b57", "seashell": "#fff5ee", "sienna": "#a0522d",
        "silver": "#c0c0c0", "skyblue": "#87ceeb", "slateblue": "#6a5acd",
        "slategray": "#708090", "slategrey": "#708090", "snow": "#fffafa",
        "springgreen": "#00ff7f", "steelblue": "#4682b4", "tan": "#d2b48c",
        "teal": "#008080", "thistle": "#d8bfd8", "tomato": "#ff6347",
        "turquoise": "#40e0d0", "violet": "#ee82ee", "wheat": "#f5deb3",
        "white": "#ffffff", "whitesmoke": "#f5f5f5", "yellow": "#ffff00",
        "yellowgreen": "#9acd32",
    }

    def parse_css_colour(value):
        """``(r, g, b, a)`` in 0-1 from a CSS colour, else ``None``: a copy of
        `_helpers.colour.parse_colour` (this file cannot import FriendChip), held
        to it by `PhaseIsDrawnAsTheRunnersDrawItTests`. Reads 3-,
        4-, 6- and 8-digit hex (a bare body only at 6 or 8 digits),
        ``rgb()``/``rgba()``, ``hsl()``/``hsla()`` and ``hwb()`` in the comma
        and the space-and-slash syntax, a CSS colour name and ``transparent``;
        anything else, a ``#`` with a non-hex digit included, is ``None``."""
        import colorsys
        import math
        import re

        def unit(x):
            return min(1.0, max(0.0, x))

        def number(token, full_scale):
            text = token.strip()
            if not text:
                return None
            try:
                if text.endswith("%"):
                    return float(text[:-1]) / 100.0
                return float(text) / full_scale
            except ValueError:
                return None

        def turns(token):
            text = token.strip()
            # "grad" ends with "rad", so the longest unit is tested first.
            for name, degrees in (("turn", 360.0), ("grad", 0.9), ("deg", 1.0),
                                  ("rad", 180.0 / math.pi)):
                if text.endswith(name):
                    try:
                        return float(text[: -len(name)]) * degrees / 360.0
                    except ValueError:
                        return None
            try:
                return float(text) / 360.0
            except ValueError:
                return None

        def hex_body(body):
            if not re.fullmatch(r"[0-9a-f]*", body):
                return None
            if len(body) in (3, 4):
                body = "".join(ch * 2 for ch in body)
            if len(body) not in (6, 8):
                return None
            pairs = [int(body[i:i + 2], 16) / 255.0 for i in range(0, len(body), 2)]
            return (pairs[0], pairs[1], pairs[2], pairs[3] if len(pairs) == 4 else 1.0)

        if not isinstance(value, str):
            return None
        text = value.strip().lower()
        if not text:
            return None
        if text == "transparent":
            return (0.0, 0.0, 0.0, 0.0)
        text = CSS_NAMED_COLOURS.get(text, text)
        if text.startswith("#"):
            return hex_body(text[1:])
        if re.fullmatch(r"[0-9a-f]+", text) and len(text) in (6, 8):
            return hex_body(text)
        match = re.fullmatch(r"(rgba?|hsla?|hwb)\(([^()]*)\)", text)
        if match is None:
            return None
        body = match.group(2)
        if "/" in body:
            head, _sep, tail = body.partition("/")
            if "/" in tail:
                return None
            alpha_token = tail.strip() or None
            parts = head.replace(",", " ").split()
        else:
            parts = body.replace(",", " ").split()
            alpha_token = parts.pop() if len(parts) == 4 else None
        if len(parts) != 3:
            return None
        alpha = 1.0
        if alpha_token is not None:
            read = number(alpha_token, 1.0)
            if read is None:
                return None
            alpha = unit(read)
        kind = match.group(1).rstrip("a") if match.group(1) != "hwb" else "hwb"
        if kind == "rgb":
            r, g, b = (number(c, 255.0) for c in parts)
            if r is None or g is None or b is None:
                return None
            return (unit(r), unit(g), unit(b), alpha)
        hue = turns(parts[0])
        first, second = (number(c, 100.0) for c in parts[1:])
        if hue is None or first is None or second is None:
            return None
        first, second = unit(first), unit(second)
        if kind == "hsl":
            r, g, b = colorsys.hls_to_rgb(hue % 1.0, second, first)
            return (r, g, b, alpha)
        white, black = first, second
        if white + black >= 1.0:
            grey = white / (white + black)
            return (grey, grey, grey, alpha)
        r, g, b = colorsys.hls_to_rgb(hue % 1.0, 0.5, 1.0)
        span = 1.0 - white - black
        return (r * span + white, g * span + white, b * span + white, alpha)

    #: ``movies.colour_preset``'s pre-migration spellings and what each means,
    #: a copy of `config.store.LEGACY_SCALAR_VALUES`' entry (this file cannot
    #: import FriendChip), held to it by `PhaseIsDrawnAsTheRunnersDrawItTests`.
    LEGACY_COLOUR_PRESETS = {"p+a": "ProtAux", "a+a": "AuxAux", "custom": "default"}

    def experiment_cell_groups(df, record, number_of):
        """``df`` with a ``cell_group`` column: each row's level-statistic group,
        as `_helpers.factors.experiment_cell_groups` names it (this file cannot
        import FriendChip; held to it by `DunnettIsShownNotRecomputedTests`).
        The channel, or ``<channel>-<cell type token>`` where the identity
        ``record`` binds that channel to two cell types across positions (a
        plate mixing orientations); a row it does not bind keeps the channel.
        ``number_of`` reads a position cell's number (`position_number`)."""
        import re

        labels = {}
        for pos, cells in ((record or {}).get("positions") or {}).items():
            for channel, cell in (cells or {}).items():
                label = str((cell or {}).get("label") or "").strip()
                labels[(int(pos), str(channel))] = label
        kinds = {}
        for (_pos, channel), label in labels.items():
            if label:
                kinds.setdefault(channel, set()).add(label)
        mixed = {ch for ch, ls in kinds.items() if len(ls) > 1}

        def group(position, channel):
            channel = str(channel)
            if channel not in mixed:
                return channel
            pos = position if isinstance(position, int) else number_of(position)
            label = labels.get((pos, channel), "")
            token = re.sub(r"[^0-9A-Za-z]+", "_", label).strip("_") or "unnamed"
            return f"{channel}-{token}" if label else channel

        return df.with_columns(pl.Series(
            "cell_group",
            [group(p, c) for p, c in df.select(["position", "channel"]).iter_rows()],
            dtype=pl.String,
        ))

    def as_cell_groups(df, record, number_of):
        """``df`` keyed on the runner's level-statistic group, as `growth_model`
        groups one experiment before it fits: ``channel`` becomes
        `experiment_cell_groups`' group (the channel itself on a usual plate,
        ``<channel>-<cell type>`` on a plate mixing orientations) and ``fluor``
        keeps the fluorophore. The grouping level (`dose_frame`) is laid over
        it after, as the runner lays it. A frame without
        ``channel`` and ``position`` is returned as it came."""
        if df is None or df.is_empty() or not {"channel", "position"} <= set(df.columns):
            return df
        return experiment_cell_groups(df, record, number_of).with_columns(
            pl.col("channel").cast(pl.String).alias("fluor"),
            pl.col("cell_group").alias("channel"),
        ).drop("cell_group")

    def config_phase_is_the_cells(config):
        """Is Phase the cells by the CONFIG alone: the only channel the runners'
        `configured_growth_channels` reads (``channels.selected``, the
        reporters of a ``fluorescence_is_expression`` experiment left out, the
        transmitted-light channels kept only when nothing else is)? A copy (this
        file cannot import FriendChip), held to it by
        `PhaseIsDrawnAsTheRunnersDrawItTests`; the page asks it when the growth
        table names no channel, as the runners never ask the table."""
        cfg = config if isinstance(config, dict) else {}

        def section(name):
            value = cfg.get(name)
            return value if isinstance(value, dict) else {}

        raw = section("channels").get("selected")
        selected = [
            s for s in (str(x).strip() for x in raw if x is not None) if s
        ] if isinstance(raw, (list, tuple)) else []
        transmitted = {
            "phase", "phase_contrast", "phasecontrast", "brightfield",
            "bright_field", "bf", "trans", "transmitted", "dic",
        }
        # On only when it is the boolean true: a quoted "false" is evidently off,
        # and the runners refuse any value that is not a boolean.
        if section("acquisition").get("fluorescence_is_expression") is True:
            selected = [c for c in selected if c.lower() in transmitted]
        kept = [c for c in selected if c.lower() not in transmitted] or selected
        return [c.lower() for c in dict.fromkeys(kept)] == ["phase"]

    def phase_cells_colour(config):
        """``(colour, unread)``: the colour the runners draw Phase in when it is
        the cells (`figure_colour_overrides`), and the Movies colour this copy
        did not read, else ``None``.

        The first selected fluorescence channel's Movies colour (a reporter
        experiment): its ``movies.channels.<channel>.colour``, else
        ``movies.colour_preset``'s colour for it, else its
        `fluorophore_colour`; with no fluorescence channel selected,
        `PHASE_CELLS_COLOUR`. A ``colour`` override is read as the runners
        read it (`parse_css_colour`: hex, ``rgb()``, ``hsl()``, ``hwb()``, a
        CSS name; alpha dropped, a line is opaque); one neither reads is named
        as unread, and the preset's colour drawn, as the runners draw it."""
        cfg = config or {}
        selected = (cfg.get("channels") or {}).get("selected") or []
        fluor = [str(c) for c in selected if is_fluor_channel(str(c))]
        if not fluor:
            return PHASE_CELLS_COLOUR, None
        channel = fluor[0]
        movies = cfg.get("movies") or {}
        entries = movies.get("channels") if isinstance(movies.get("channels"), dict) else {}
        entry = next(
            (v for k, v in entries.items() if str(k).lower() == channel.lower()), None
        )
        spec = entry.get("colour") if isinstance(entry, dict) else None
        unread = None
        if spec:
            parsed = parse_css_colour(spec)
            if parsed is not None:
                return "#" + "".join(
                    f"{round(min(1.0, max(0.0, x)) * 255):02X}" for x in parsed[:3]
                ), None
            unread = str(spec).strip()
        wanted = str(movies.get("colour_preset") or "").strip().lower()
        # A pre-migration spelling means what the runners read it as.
        wanted = LEGACY_COLOUR_PRESETS.get(wanted, wanted).lower()
        preset = next(
            (k for k in CHANNEL_COLORS if k.lower() == wanted), "default"
        )
        row = next(
            (v for k, v in CHANNEL_COLORS[preset].items()
             if k.lower() == channel.lower()), None
        )
        return (row or fluorophore_colour(channel)), unread

    def preset_hex(channel, preset="default"):
        """The hex colour of ``channel`` under the experiment's ``preset``.

        ``preset`` is a preset name, or the identity record's own per-channel
        table (`cell_identity.json`, any Culture words and fluorophores). An
        unknown preset reads the default palette; Phase, however spelled, is the
        chamber average's grey, as in the runners' `channel_colour`; a channel
        neither names takes its `fluorophore_colour`. Charts call `channel_hex`,
        which also knows when Phase is the cells.
        """
        if isinstance(preset, dict):
            own = (preset.get(str(channel)) or {}).get("color")
            if own:
                return own
            preset = "default"
        palette = CHANNEL_COLORS.get(preset, CHANNEL_COLORS["default"])
        found = palette.get(str(channel))
        if found:
            return found
        if str(channel).lower() == "phase":
            return CHANNEL_COLORS["default"]["Phase"]
        return fluorophore_colour(channel)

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

    def cell_type_label(channel, preset="default"):
        """What a legend calls ``channel``: its cell type and fluorophore
        ("Prototroph (GFP)"), "GFP (role not declared)" for a fluorescence
        channel without a binding, and any other channel (Phase, DIC) by its own
        name. A plate mixing orientations names a level-statistic group
        ``<channel>-<cell type token>`` (``GFP-Prototroph``, the runners'
        `experiment_cell_group`), which is that cell type on that channel
        ("Prototroph (GFP)")."""
        ch = str(channel)
        if isinstance(preset, dict):
            own = str((preset.get(ch) or {}).get("label") or "")
            if own:
                # An unbound channel's own label already names it.
                named = own.lower() == ch.lower() or own.startswith(f"{ch} (")
                return own if named else f"{own} ({ch})"
        else:
            role = CELL_TYPES.get(preset, {}).get(ch)
            if role:
                return f"{role} ({ch})"
        # The group's token comes from `cell_type_token`, so it holds no hyphen
        # and starts with a letter; a fluorophore word after the hyphen
        # (`Texas-Red`) is the channel's own name, not a group.
        head, _sep, token = ch.rpartition("-")
        if (head and token[:1].isalpha() and is_fluor_channel(head)
                and not is_fluor_channel(token)):
            return f"{token.replace('_', ' ')} ({head})"
        if isinstance(preset, dict):
            return ch
        # The runners' rule (`cell_type_of`): any fluorescence channel the
        # binding does not name, never only the two the presets spell.
        if is_fluor_channel(ch):
            return f"{ch} (role not declared)"
        return ch

    def cell_type_label_expr(preset, channels=()):
        """A Vega expression mapping a channel name to its cell-type label: the
        names the preset (or the identity table) spells and ``channels``, the
        page's own, so a legend names every channel as the Cell types control
        does. Any other value (a microscope, Phase) passes through unchanged."""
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

    # ── The grouping axis ────────────────────────────────────────────────────
    # ONE per-position factor, not necessarily a Cm dose — nothing below may assume a
    # numeric level or a `cm_concentration` column: the grouping axis may be
    # categorical. Internally the level column is `level`; resolved at read.
    LEVEL_COLUMN = "level"
    #: Names the level has been written under on disk, newest last.
    LEGACY_LEVEL_COLUMNS = ("cm_concentration", "chloramphenicol_concentration")
    #: COPIED from `_helpers/plotting.CM_CONCENTRATION_UNIT` — a template cannot
    #: import FriendChip, so the two are held equal by a parity test instead. The
    #: quantity Cm is recorded here in MICROMOLAR; these notebooks said µg/mL and
    #: plotted the same numbers, so the dose axis named a different physical
    #: quantity from every runner figure over the same data.
    CM_CONCENTRATION_UNIT = "µM"
    CM_AXIS_LABEL = f"Chloramphenicol concentration ({CM_CONCENTRATION_UNIT})"

    #: The axis a pre-factor-model experiment carries, so it renders as before.
    CM_AXIS = {
        "name": "Cm", "column": "cm_concentration", "label": CM_AXIS_LABEL,
        "short": "Cm", "numeric": True, "levels": [],
        "unit": CM_CONCENTRATION_UNIT,
    }

    def cm_axis_with_unit(unit, levels, numeric):
        """The legacy Cm axis, honouring a unit the factor profile declares.

        Mirrors `_helpers/factors.axis_label`: the friendly wording is a shortcut
        for ONE unit, so a sheet declaring another (`Cm_mM`) must keep its own
        label rather than have µM asserted over it.
        """
        declared = (unit or "").strip().replace("\u03bc", "\u00b5")
        if not declared or declared == CM_CONCENTRATION_UNIT:
            return {**CM_AXIS, "levels": levels, "numeric": numeric,
                    "unit": CM_CONCENTRATION_UNIT}
        return {**CM_AXIS, "levels": levels, "numeric": numeric,
                "unit": declared, "label": f"Cm ({declared})"}

    def axis_from_profile(profile: dict | None, role: str = "group_by") -> dict:
        """Describe the factor bound to ``role`` (``group_by`` unless told the
        ``dose``) from ``factors.json``.

        ``factors.json`` is ``FactorTable.profile()``, written beside
        ``growth_data.csv`` by every post-F2 run. Absent, or with no factor bound
        to the role, we fall back to the legacy Cm axis — which is exactly
        what such an experiment's tables and filenames already say.
        """
        name = ((profile or {}).get("roles") or {}).get(role)
        entry = ((profile or {}).get("factors") or {}).get(name) if name else None
        if not name or entry is None:
            return dict(CM_AXIS)
        unit = entry.get("unit")
        # `Antibiotic_uM` labels and slugs off its QUANTITY, never its unit.
        quantity = name[: name.rindex("_")] if unit and "_" in name else name
        slug = re.sub(r"[^0-9a-zA-Z]+", "_", quantity.strip().lower()).strip("_")
        levels = list(entry.get("levels") or [])
        numeric = bool(entry.get("numeric"))
        if slug in ("", "cm"):
            # Mirrors `factors.axis_slug`: a Cm axis keeps every legacy name.
            return cm_axis_with_unit(unit, levels, numeric)
        return {
            "name": name, "column": slug, "short": quantity,
            "label": f"{quantity} ({unit})" if unit else quantity,
            "numeric": numeric, "levels": levels, "unit": unit,
        }

    def find_level_column(df, axis: dict) -> str | None:
        """The column holding the grouping level, whatever it is called on disk.

        Emitted tables name it after the bound factor (``medium``), pre-factor ones
        ``cm_concentration``, the aggregate ``chloramphenicol_concentration``. None
        means no level (an ungrouped analysis). A candidate present but entirely
        null does not count: an all-null level groups every level into one bucket.

        """
        if df is None or not hasattr(df, "columns"):
            return None
        candidates = (axis["column"], LEVEL_COLUMN, *LEGACY_LEVEL_COLUMNS)

        def _has_values(col: str) -> bool:
            try:
                return bool(df[col].is_not_null().any())
            except Exception:  # noqa: BLE001 - besteffort: an odd dtype still counts
                return True

        for c in candidates:
            if c in df.columns and _has_values(c):
                return c
        for c in candidates:                      # the legacy categorical shape
            label = f"{c}_label"
            if label in df.columns and _has_values(label):
                return label
        for c in candidates:  # every candidate empty: keep the rename stable
            if c in df.columns:
                return c
        return None

    def with_level(df, axis: dict):
        """Rename an emitted table's level column to the internal ``level``."""
        if df is None or df.is_empty():
            return df
        col = find_level_column(df, axis)
        if col is None or col == LEVEL_COLUMN:
            return df
        return df.rename({col: LEVEL_COLUMN})

    def read_level_csv(path, axis=None, *, all_levels=False, **kwargs):
        """``pl.read_csv``, keeping a level column as the text written.

        polars types a column of only true/false words (any case) as Boolean,
        and once parsed the spelling is gone: a level named ``TRUE`` then shows
        as ``1``. A level column that came back Boolean is read again
        as String; a numeric level stays numeric. The level columns are
        ``find_level_column``'s candidates for ``axis`` and their ``_label``
        twins, or, with ``all_levels``, every column but the position.
        """
        df = pl.read_csv(path, **kwargs)
        if all_levels:
            names = {c for c in df.columns if c not in ("position", "Pos")}
        elif axis is not None:
            base = (axis["column"], LEVEL_COLUMN, *LEGACY_LEVEL_COLUMNS)
            names = {*base, *(f"{c}_label" for c in base)}
        else:
            return df
        boolean = [
            c for c, t in df.schema.items() if c in names and t == pl.Boolean
        ]
        if not boolean:
            return df
        return pl.read_csv(
            path, schema_overrides={c: pl.String for c in boolean}, **kwargs
        )

    def format_level(v):
        """Display one level. Numeric levels keep their compact old rendering."""
        if v is None:
            return "NA"
        try:
            f = float(v)
        except (TypeError, ValueError):
            return str(v)
        return str(int(f)) if f.is_integer() else f"{f:g}"

    def add_level_column(
        growth_df: pl.DataFrame, factors_df: pl.DataFrame, axis: dict
    ) -> pl.DataFrame:
        """Join the bound grouping factor onto growth_data.csv by position.

        `growth_data.csv` carries no level column of its own; `factors.csv`
        (written beside it) carries every factor, one column per factor, and
        `axis["name"]` names the bound one. A pre-F2 experiment has no
        `factors.csv`, so the caller passes the legacy `cm_concentrations.csv`
        reshaped to the same two columns.
        """
        if LEVEL_COLUMN in growth_df.columns:
            return growth_df
        existing = find_level_column(growth_df, axis)
        if existing is not None:
            return growth_df.rename({existing: LEVEL_COLUMN})
        empty = growth_df.with_columns(
            pl.lit(None).cast(pl.Float64).alias(LEVEL_COLUMN)
        )
        if factors_df.is_empty() or "position" not in growth_df.columns:
            return empty
        src = next(
            (c for c in factors_df.columns if c.lower() == str(axis["name"]).lower()),
            None,
        )
        if src is None or "position" not in factors_df.columns:
            return empty
        # Joined on the position's NUMBER (`position_number`), never its
        # spelling: `factors.csv` writes `1` where another table may write
        # `Pos01`, and a chamber `10401` where one may write `Pos04-01`. A
        # cell with no number joins on its text.
        def _key(column):
            return pl.col(column).cast(pl.String).map_elements(
                lambda p: (f"#{n}" if (n := position_number(p)) is not None
                           else str(p)),
                return_dtype=pl.String,
            ).alias("_pos_key")

        joined = (
            factors_df.select([_key("position"), pl.col(src).alias(LEVEL_COLUMN)])
            .drop_nulls("_pos_key")
            .unique("_pos_key", keep="first", maintain_order=True)
        )
        return (
            growth_df.with_columns(_key("position"))
            .join(joined, on="_pos_key", how="left", maintain_order="left")
            .drop("_pos_key")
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

    def split_baselines(means: dict) -> tuple[dict, dict]:
        """``{group: level-0 mean or None}`` -> ``(kept, left_out)``: the
        groups ``positive_baseline`` accepts, and the rest with their mean
        (None = no level-0 value at all), so a caller names what it left out."""
        kept = {k: float(v) for k, v in means.items() if positive_baseline(v)}
        left_out = {
            k: (None if v is None else float(v))
            for k, v in means.items() if k not in kept
        }
        return kept, left_out

    def no_baseline_note(left_out: dict, axis_short: str, name=str,
                         consequence: str = "") -> str:
        """The markdown naming each group a normalise toggle could not divide,
        with its level-0 mean; "" when none was left out."""
        if not left_out:
            return ""
        parts = [
            f"{name(k)} (no {axis_short}=0 value)" if v is None
            else f"{name(k)} ({axis_short}=0 mean {v:.3g})"
            for k, v in sorted(left_out.items(), key=lambda kv: str(kv[0]))
        ]
        return (
            f"**No positive {axis_short}=0 baseline:** {', '.join(parts)}. "
            f"Dividing by a zero or negative {axis_short}=0 mean would break or "
            f"reverse the order of the doses{consequence}."
        )

    def normalise_to_baseline(
        df: pl.DataFrame, metric: str, axis: dict,
        group_by: str | list[str] = "channel",
    ) -> tuple[pl.DataFrame, str, dict]:
        """Return (df_with_``_normalised``, y_label, left_out), or the frame
        unchanged with no ``left_out``.

        "Normalise to zero dose" needs a zero, so it applies only to a numeric
        axis. On a categorical one there is no baseline level to divide by —
        refuse rather than nominate an arbitrary level as the reference. Each
        group is divided by its own level-0 mean only when ``positive_baseline``
        accepts it; the others leave the normalised frame and come back in
        ``left_out`` (``{group: level-0 mean or None}``) for the caller to name.
        """
        if df.is_empty() or metric not in df.columns or not axis["numeric"]:
            return df, metric, {}
        g = [group_by] if isinstance(group_by, str) else list(group_by)

        def _key(row):
            return row[0] if len(g) == 1 else tuple(row)

        means = {
            _key(row): None for row in df.select(g).unique().rows()
            if all(v is not None for v in row)
        }
        level0 = (
            df.filter(pl.col(LEVEL_COLUMN).cast(pl.Float64, strict=False) == 0)
            .group_by(g)
            .agg(pl.col(metric).mean().alias("_base"))
        )
        for row in level0.rows():
            if _key(row[:-1]) in means:
                means[_key(row[:-1])] = row[-1]
        kept, left_out = split_baselines(means)
        kept_df = pl.DataFrame(
            [
                {**dict(zip(g, k if len(g) > 1 else (k,))), "_base": v}
                for k, v in kept.items()
            ],
            schema={**{c: df.schema[c] for c in g}, "_base": pl.Float64},
        )
        out = (
            df.join(kept_df, on=g, how="inner")
            .with_columns((pl.col(metric) / pl.col("_base")).alias("_normalised"))
            .drop("_base")
        )
        return (
            out.drop_nulls(subset=["_normalised"]),
            f"normalised (÷ {axis['short']}=0 mean)",
            left_out,
        )

    #: The Greulich root selection, and it must match
    #: `growth_model._greulich_roots` exactly — this is a COPY, because a
    #: standalone notebook cannot import FriendChip, and it is the copy that
    #: missed the three fixes the production version carries.
    #: A parity test in the maintainers' suite runs both against each other on
    #: fixture inputs, so the copy cannot drift again.
    #:
    #: * **c = 0 returns 1.0 analytically** — it is the model's definition and
    #:   the point every other value is normalised against.
    #: * **Root selection is RELATIVE, not absolute.** `np.isclose(imag, 0)`
    #:   compares against an absolute 1e-8 and so mis-rejects a genuine root of
    #:   size ~1; the real root is the one whose imaginary part is smallest
    #:   relative to its own magnitude.
    #: * **No silent 0.0.** With no root in [0, 1] the model has no prediction
    #:   there, and NaN says so. A fabricated 0.0 is a point the model never
    #:   made, and it is what turned an unrepresentable parameter into a deep
    #:   spurious minimum.
    def greulich_z(a, IC50, lambda0_star):
        """Normalised growth z(c) of the Greulich model at the doses ``a``.

        z(0) = 1 by definition. Elsewhere z is the largest real root in [0, 1]
        of z³ − z² + (λ²/4 + (c / (2·IC50))·λ)·z − λ²/4, and NaN where the cubic
        has none. The parity test runs this with nothing but ``np`` in scope.
        """
        doses = np.atleast_1d(np.asarray(a, dtype=float))
        z = np.full(doses.shape, np.nan)
        quarter = 0.25 * lambda0_star**2
        for i, c in enumerate(doses):
            if c == 0.0:
                z[i] = 1.0
                continue
            r = np.roots([1.0, -1.0, quarter + (c / (2 * IC50)) * lambda0_star, -quarter])
            size = np.maximum(np.abs(r), 1e-12)
            real = r.real[np.abs(r.imag) / size < 1e-6]
            inside = real[(real >= 0.0) & (real <= 1.0)]
            if inside.size:
                z[i] = inside.max()
        return z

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

    def ic50_start(x, y):
        """Where the IC50 search starts: the dose at which y crosses 0.5.

        The runner's rule (`growth_model._ic50_start`): the first point exactly
        at 0.5, else the linear interpolate across the first pair straddling it,
        else the dose nearest 0.5; a start that is not positive becomes half the
        highest dose (1.0 if that is not positive either).
        """
        doses = np.asarray(x, dtype=float)
        values = np.asarray(y, dtype=float)
        finite = np.isfinite(doses) & np.isfinite(values)
        doses, values = doses[finite], values[finite]
        if doses.size == 0:
            return 1.0
        top = float(doses.max())
        half_top = top / 2 if top > 0 else 1.0
        order = np.argsort(doses)
        doses, values = doses[order], values[order]
        for i in range(doses.size - 1):
            c_lo, c_hi = doses[i], doses[i + 1]
            v_lo, v_hi = values[i], values[i + 1]
            if v_lo == 0.5:
                return float(c_lo) if c_lo > 0 else half_top
            if (v_lo - 0.5) * (v_hi - 0.5) < 0 and c_hi != c_lo:
                crossing = c_lo + ((0.5 - v_lo) / (v_hi - v_lo)) * (c_hi - c_lo)
                return float(crossing) if crossing > 0 else half_top
        nearest = doses[int(np.argmin(np.abs(values - 0.5)))]
        return float(nearest) if nearest > 0 else half_top

    def fit_sigma(x, sem):
        """The per-point sigma for `curve_fit`, or None for an unweighted fit —
        `growth_model._fit_sigma`'s rule, held to it by `GreulichParityTests`.

        On one experiment the anchor keeps its own across-position SEM; the
        multi-replicate case (anchor SEM 0 → the smallest dosed SEM, inert on a
        zero residual) is carried so the copy stays the runner's rule whole. A
        dosed point without a usable SEM makes the fit unweighted.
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

    def normalised_level_points(level, value):
        """`(x, y, sem, baseline)` — the points `growth_model` fits on ONE
        acquisition, or None without a strictly positive level-0 baseline.

        Each row is divided by the channel's level-0 mean; per level, `y` is the
        mean of those ratios and `sem` their across-row SEM, with the baseline's
        own relative SEM added in quadrature at every dosed level
        (`_date_level_normalised` + `_propagate_baseline_error`, held to them by
        `GreulichParityTests`). The level-0 point keeps its own spread. Before the
        fit was weighted here too, this notebook fitted the means
        unweighted, so its IC50 ± could
        differ from the runner's on the same experiment.
        """
        level = np.asarray(level, dtype=float)  # level-coercion-ok: fit_greulich's numeric-axis gate
        value = np.asarray(value, dtype=float)
        ok = np.isfinite(level) & np.isfinite(value)
        level, value = level[ok], value[ok]
        at_zero = level == 0
        if not at_zero.any():
            return None
        baseline = float(np.mean(value[at_zero]))
        # Strictly positive: a negative baseline on the signed metric reverses
        # the ratio's meaning (growth_model).
        if not np.isfinite(baseline) or baseline <= 0:
            return None
        ratio = value / baseline
        x = np.unique(level)
        y = np.empty(x.size)
        sem = np.empty(x.size)
        for i, c in enumerate(x):
            r = ratio[level == c]
            y[i] = r.mean()
            sem[i] = r.std(ddof=1) / max(r.size ** 0.5, 1) if r.size > 1 else np.nan
        rel_z = sem[x == 0][0]
        with np.errstate(divide="ignore", invalid="ignore"):
            rel_x = np.where(y != 0, sem / np.abs(y), np.nan)
            propagated = np.abs(y) * np.hypot(rel_x, rel_z)
        usable = np.isfinite(rel_z) and rel_z > 0
        dosed = (x != 0) & np.isfinite(propagated)
        if usable:
            sem = np.where(dosed, propagated, sem)
        return x, y, sem, baseline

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

    #: How a per-level group is named: a copy of `growth_model._LEVEL_GROUP_NAME`,
    #: held to it by `AnExperimentsGreulichFitReadsTheDoseTests`.
    LEVEL_GROUP_NAME = "{base} [{factor}: {level}]"

    def blank_cell(value) -> bool:
        """A missing or blank cell (`growth_model._blank`)."""
        return value is None or value != value or not str(value).strip()

    def group_level_text(value) -> str:
        """The text a level is grouped by: a copy of `factors.level_group_label`
        (injective over numbers, a text level verbatim)."""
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

    def factor_axis_name(name) -> str:
        """`axis_from_factor_name(name).name`: a blank name and the Cm aliases
        read as one factor, so a dose named one way and a grouping axis named
        the other are the same factor."""
        clean = str(name or "").strip()
        alias = not clean or clean.lower() in {"cm", "chloramphenicol"}  # lab-term-exempt: the default Cm axis alias
        return "Cm" if alias else clean

    def factor_by_position(factors_df: pl.DataFrame, name) -> dict:
        """``{position number: value}`` of one ``factors.csv`` column, found
        case-insensitively as the factor table finds a name; {} without it."""
        if factors_df is None or factors_df.is_empty() or not name:
            return {}
        col = next(
            (c for c in factors_df.columns if c.lower() == str(name).lower()), None
        )
        if col is None or "position" not in factors_df.columns:
            return {}
        return {
            position_number(p): v
            for p, v in zip(factors_df["position"].to_list(),
                            factors_df[col].to_list(), strict=True)
            if position_number(p) is not None
        }

    def partial_coverage_note(missing, what: str) -> str:
        """`coverage_message` for a partial coverage, in the runner's words."""
        names = ", ".join(position_name(p) for p in sorted(missing))
        return (
            f"No {what} for position(s): {names}. Add a value for them in "
            "Metadata.txt or samples.csv (one row per position) and re-run."
        )

    def dose_view_of(profile: dict | None, factors_df: pl.DataFrame,
                     table: pl.DataFrame, declared=()) -> dict:
        """Which factor the Greulich fit reads, and within which levels.

        A copy of `growth_model._dose_levels_for_fit` and
        `_experiment_grouping_levels`, held to them by
        `AnExperimentsGreulichFitReadsTheDoseTests`. A curve is a
        dose-response, so its x is the factor bound to ``analysis.factors.dose``
        (as ``factors.json`` records it resolved), never the grouping axis.
        ``apart`` is False where no dose is bound (the single-axis design the
        grouping level is fitted on, as before) or the two roles bind one
        factor; then nothing here changes the tab. When ``group_by`` binds
        another factor with more than one level over ``table`` (the scope's
        rows before the sparse and coupled gates, as the runner counts them),
        ``within`` names it and each (channel, level) gets its own curve. The
        positions the user DECLARED excluded are not counted among the levels,
        as the runner does not count them: they leave every
        per-level fit, so a blank level on one is no refusal, and a level only
        they carry adds no curve.

        ``reason`` is why no fit is drawn: a dose that is not a numeric,
        varying factor (the runner's skip), or a position the sheet gives no
        dose or no level while others have one (the runner's refusal).

        Args:
            profile: ``factors.json`` (`FactorTable.profile`); None or {} when
                the experiment has none.
            factors_df: ``factors.csv`` with a string ``position`` column.
            table: The scope's growth table before the sparse and coupled gates.
            declared: The position numbers the user declared excluded
                (`declared_exclusions`); none by default.
        """
        roles = (profile or {}).get("roles") or {}
        dose, group = roles.get("dose") or None, roles.get("group_by") or None
        view = {"apart": False, "axis": None, "reason": None, "doses": {},
                "within": None, "levels": {}}
        if dose is None or (
            group is not None
            and factor_axis_name(group).casefold() == factor_axis_name(dose).casefold()
        ):
            return view
        view["apart"] = True
        view["axis"] = axis_from_profile(profile, "dose")
        entry = next(
            (v for k, v in ((profile or {}).get("factors") or {}).items()
             if k.lower() == str(dose).lower()), None,
        )
        if entry is None or not entry.get("numeric"):
            view["axis"]["numeric"] = False
            view["reason"] = f"'{dose}' is not a numeric dose"
            return view
        if not entry.get("varies"):
            view["axis"]["numeric"] = False
            view["reason"] = f"'{dose}' is constant, so there is no dose range to fit"
            return view
        positions = sorted({
            n for n in (position_number(p) for p in
                        (table["position"].to_list()
                         if "position" in table.columns else []))
            if n is not None
        })
        doses = factor_by_position(factors_df, dose)
        missing = [p for p in positions if blank_cell(doses.get(p))]
        if missing and len(missing) < len(positions):
            view["reason"] = partial_coverage_note(missing, dose)
            return view
        view["doses"] = {p: doses.get(p) for p in positions}
        if group is None:
            return view
        # The grouping levels are counted without the declared positions, as
        # `_experiment_grouping_levels` counts them; the dose above, like the
        # runner's dose coverage, over every position.
        left_out = {int(p) for p in declared}
        positions = [p for p in positions if p not in left_out]
        level_map = factor_by_position(factors_df, group)
        missing = [p for p in positions if blank_cell(level_map.get(p))]
        if missing and len(missing) < len(positions):
            view["reason"] = (
                partial_coverage_note(missing, factor_axis_name(group))
                + " The dose-response is fitted once per level of this factor, "
                "so a position without one has no curve to join."
            )
            return view
        levels = {
            p: group_level_text(level_map.get(p)) for p in positions
            if not blank_cell(level_map.get(p))
        }
        if len(set(levels.values())) > 1:
            view["within"] = factor_axis_name(group)
            view["levels"] = levels
        return view

    def dose_frame(df: pl.DataFrame, view: dict) -> pl.DataFrame:
        """The rows a dose view draws and fits when the dose is not the
        grouping axis (``view["apart"]``): ``level`` holds each position's
        DOSE, and with ``view["within"]`` the ``channel`` key is the runner's
        per-level group, ``<channel> [<factor>: <level>]`` (`_group_by_level`),
        so normalising to dose 0, the fit and every line run once per level and
        nothing pools them. ``base_channel`` keeps the channel (its colour and
        legend), ``group_level`` the level; Phase keeps its name. Empty when the
        view has a ``reason``: there is nothing to fit.

        Args:
            df: Growth rows with ``position`` and ``channel``.
            view: `dose_view_of`'s verdict.
        """
        if not view.get("apart"):
            return df
        if view.get("reason") or df.is_empty():
            return df.head(0)
        numbers = [position_number(p) for p in df["position"].to_list()]
        # `dose_view_of` gave no reason, so every dose is a number.
        doses = [view["doses"].get(n) for n in numbers]
        dose = pl.Series(
            LEVEL_COLUMN, [None if blank_cell(v) else float(v) for v in doses],
            dtype=pl.Float64,
        )
        bases = [str(c) for c in df["channel"].to_list()]
        factor = view.get("within")
        levels = [
            None if factor is None or b.lower() == "phase"
            else view["levels"].get(n)
            for b, n in zip(bases, numbers, strict=True)
        ]
        keys = [
            b if lv is None else LEVEL_GROUP_NAME.format(base=b, factor=factor, level=lv)
            for b, lv in zip(bases, levels, strict=True)
        ]
        return df.with_columns(
            dose,
            pl.Series("base_channel", bases, dtype=pl.String),
            pl.Series("group_level", levels, dtype=pl.String),
            pl.Series("channel", keys, dtype=pl.String),
        )

    def fit_greulich(
        df: pl.DataFrame, axis: dict, metric: str = "growth_rate_all_windows"
    ) -> tuple[pl.DataFrame, pl.DataFrame]:
        """This notebook's own Greulich fit: `(results, curve)`.

        The runner's points and weights on one acquisition
        (`normalised_level_points`, `fit_sigma`) over every row in the current
        view, each channel normalised by its level-0 mean; it fits whatever
        metric the sidebar names, the runner only four. A non-monotone channel
        is refused, never fitted (`check_monotonic`), and the verdict on a fit
        that returned is `fit_status`'s. The curve is drawn for usable fits only
        and carries the channel's baseline, so the tab can put it back on a raw
        axis.
        """
        if df.is_empty():
            return pl.DataFrame(), pl.DataFrame()
        if not axis["numeric"]:
            refusal = f"skipped: '{axis['short']}' is not a dose axis"
            rows = [
                {"channel": ch, "status": refusal}
                for ch in sorted(df["channel"].drop_nulls().unique().to_list())
            ]
            return (pl.DataFrame(rows) if rows else pl.DataFrame()), pl.DataFrame()

        nan = float("nan")
        data = df.with_columns(pl.col("level").cast(pl.Float64, strict=False))
        rows = []
        curve_rows = []
        for ch in sorted(data["channel"].drop_nulls().unique().to_list()):
            if str(ch).lower() == "phase":
                continue
            sub = data.filter(
                (pl.col("channel") == ch)
                & pl.col("level").is_not_null()
                & pl.col(metric).is_not_null()
            )
            row = {
                "channel": ch, "IC50": nan, "IC50_se": nan,
                "half_inhibition_dose": nan,
                "half_inhibition_dose_extrapolated": None, "lambda0_star": nan,
                "lambda0_star_se": nan, "R2": nan, "RMSE": nan,
                "n_points": sub["level"].n_unique(), "baseline": nan,
            }
            rows.append(row)
            if row["n_points"] < 4:
                row["status"] = "skipped: <4 concentrations"
                continue
            points = normalised_level_points(
                sub["level"].to_numpy(), sub[metric].to_numpy()
            )
            if points is None:
                row["status"] = f"skipped: no positive {axis['short']}=0 baseline"
                continue
            x, y, sem, zero_mean = points
            sigma = fit_sigma(x, sem)
            # Units behind each level's SEM: the rows `normalised_level_points`
            # averaged at that level (finite level and value).
            _lv = np.asarray(sub["level"].to_numpy(), dtype=float)  # level-coercion-ok: numeric-axis gate above
            _vv = np.asarray(sub[metric].to_numpy(), dtype=float)
            _lv = _lv[np.isfinite(_lv) & np.isfinite(_vv)]
            n_sem = np.array([np.count_nonzero(_lv == c) for c in x], dtype=float)
            df_sem = greulich_ci_df(x, n_sem, sem, sigma is not None)
            monotone, why = check_monotonic(x, y)
            if not monotone:
                row["baseline"] = zero_mean
                row["status"] = f"skipped: non-monotone dose-response ({why})"
                continue
            try:
                c_top = np.nanmax(x)
                ic50_ceiling = max(0.02, 5 * c_top)
                start = float(
                    np.clip(ic50_start(x, y), 0.0101, 0.999 * ic50_ceiling)
                )
                absolute, pcov_factor = covariance_rule(x, sigma)
                popt, pcov = curve_fit(
                    greulich_z, x, y, p0=[start, 1.0], sigma=sigma,
                    absolute_sigma=absolute,
                    bounds=([0.01, 0.2], [ic50_ceiling, 3.0]), max_nfev=20000,
                )
                pcov = pcov * pcov_factor
                residual = y - greulich_z(x, *popt)
                ss_res = np.sum(residual**2)
                ss_tot = np.sum((y - y.mean()) ** 2)
                r2 = 1.0 - ss_res / ss_tot if ss_tot != 0 else nan
                se = np.sqrt(np.diag(pcov))
                _lof = lack_of_fit(x, y, greulich_z(x, *popt), sigma, df_sem)
                # The runner's search range for the half dose: 10× the top dose.
                half = _half_inhibition_dose(popt[0], popt[1], 10 * c_top)
                status, usable = fit_status(
                    r2, popt[0], se[0], c_top, _lof[3],
                    rho=popt[1], ic50_ceiling=ic50_ceiling, half=half,
                )
                drawn = []
                if usable:
                    grid = np.linspace(0, 1.05 * c_top, 160)
                    drawn = [
                        {"channel": ch, "level": float(d), "value": float(v),
                         "baseline": zero_mean}
                        for d, v in zip(grid, greulich_z(grid, *popt), strict=True)
                    ]
                row.update({
                    "IC50": popt[0], "IC50_se": se[0],
                    "half_inhibition_dose": half,
                    "half_inhibition_dose_extrapolated": half_dose_extrapolated(
                        half, c_top
                    ),
                    "lambda0_star": popt[1], "lambda0_star_se": se[1],
                    "R2": r2, "RMSE": np.sqrt(np.mean(residual**2)),
                    "baseline": zero_mean, "status": status,
                })
            except Exception as exc:  # noqa: BLE001 - boundary: the row's status
                row["status"] = f"fit failed: {exc}"
                continue
            curve_rows.extend(drawn)

        results = pl.DataFrame(rows) if rows else pl.DataFrame()
        curve = pl.DataFrame(curve_rows) if curve_rows else pl.DataFrame()
        return results, curve

    return (
        CHANNEL_COLORS,
        LEVEL_COLUMN,
        LEVEL_GROUP_NAME,
        PHASE_CELLS_COLOUR,
        add_level_column,
        as_cell_groups,
        axis_from_profile,
        cell_type_label,
        cell_type_label_expr,
        check_monotonic,
        config_phase_is_the_cells,
        dose_frame,
        dose_view_of,
        experiment_cell_groups,
        find_level_column,
        fit_greulich,
        fit_status,
        fluorophore_colour,
        format_level,
        no_baseline_note,
        normalise_to_baseline,
        phase_cells_colour,
        phase_is_the_cells,
        position_name,
        position_number,
        preset_hex,
        read_level_csv,
        with_level,
    )


# ─── Experiment path ──────────────────────────────────────────────────────────
@app.cell(hide_code=True)
def _(mo):
    _args = mo.cli_args()
    # The template is copied INTO the experiment dir, so "." IS the experiment root.
    # Relative by construction: resolved against `mo.notebook_dir()` (marimo does not
    # chdir), never an absolute path — the share mounts differently per machine.
    _default = _args.get("experiment", "") or "."
    experiment_path_input = mo.ui.text(
        value=_default,
        label="Experiment directory",
        placeholder=". (the notebook's own directory) or ../another_experiment",
        full_width=True,
    )
    # Displayed in the sidebar with every other shared control, not here.
    return (experiment_path_input,)


@app.cell(hide_code=True)
def _(Path, experiment_path_input, mo):
    # A relative value (the default ".") is resolved against the notebook's own directory, not
    # the process working directory — marimo does not chdir, so cwd is wherever the user
    # launched from and would make the same notebook resolve differently per invocation.
    # Absolute values are honoured as-is.
    _raw = experiment_path_input.value.strip()
    if _raw:
        _p = Path(_raw).expanduser()
        if not _p.is_absolute():
            _nbdir = mo.notebook_dir()
            _p = (_nbdir / _p) if _nbdir is not None else _p
        experiment_path = _p.resolve()
    else:
        experiment_path = None
    return (experiment_path,)


@app.cell(hide_code=True)
def _(experiment_path, json, mo, re):
    #: THE SCOPE — which cells the growth views describe: the
    #: whole chamber, or the cells within R µm of the partner (each
    #: `interface_<R>um` scope growth_analysis wrote). Read off its record
    #: `growth_scopes.json`, never the config — a scope is absent legitimately
    #: (no proximity table). Never pooled, like a split. The whole-chamber-only
    #: analyses (radius, single cell, interaction model, lineage selection, data
    #: quality) ignore it.
    _written = []
    if experiment_path is not None:
        try:
            _written = json.loads(
                (experiment_path / "Growth_rates_analysis" / "growth_scopes.json")
                .read_text(encoding="utf-8")
            ).get("scopes_written") or []
        except (OSError, ValueError, AttributeError):
            _written = []
    _scope_options = {"whole chamber (every cell)": "whole_chamber"}  # scope-door-exempt: template copy
    # A copy of io.scopes.parse_scope: `interface_<R>um` = auxotroph at the
    # interface, prototroph whole chamber (the default);
    # `interface_both_<R>um` = both strains at the interface.
    _parsed = []
    for _s in (str(s) for s in _written):
        _m = re.fullmatch(r"interface_(both_)?([0-9]+(?:p[0-9]+)?)um", _s)  # scope-door-exempt: template copy of io.scopes.parse_scope
        if _m:
            _parsed.append((bool(_m.group(1)), float(_m.group(2).replace("p", ".")), _s))
    for _both, _r, _s in sorted(_parsed):
        _label = (
            f"interface {_r:g} µm, both strains"
            if _both else
            f"interface {_r:g} µm"
        )
        _scope_options[_label] = _s
    scope_title = f"Analysis scope ({len(_scope_options)} available)"
    scope_select = mo.ui.dropdown(
        options=_scope_options, value="whole chamber (every cell)", label="",
    )
    return scope_select, scope_title


# ─── Data loading ─────────────────────────────────────────────────────────────
@app.cell(hide_code=True)
def _(json, pl, re, read_level_csv, with_level):
    def load_config(experiment_path):
        if experiment_path is None:
            return {}
        p = experiment_path / "friendchip_config.json"
        if not p.exists():
            return {}
        with open(p) as fh:
            return json.load(fh)

    def prescope_growth_table(experiment_path):
        """The root ``growth_data.csv`` of a tree analysed before the scope
        layout, when it has no whole-chamber table: what the page names, never
        reads. ``None`` otherwise."""
        if experiment_path is None:
            return None
        _root = experiment_path / "Growth_rates_analysis"
        _old = _root / "growth_data.csv"  # scope-door-exempt: names a pre-scope table, never read
        _new = _root / "whole_chamber" / "growth_data.csv"  # scope-door-exempt: template copy
        return _old if _old.is_file() and not _new.is_file() else None

    def load_growth_data(experiment_path, scope="whole_chamber") -> pl.DataFrame:  # scope-door-exempt: template copy
        if experiment_path is None:
            return pl.DataFrame()
        # A copy of io.scopes.growth_data_csv (a template cannot import FriendChip):
        # the scope's table only. A root `growth_data.csv` (a tree analysed before
        # the scope layout) is never read, as by every stage: such a tree is
        # re-analysed.
        p = experiment_path / "Growth_rates_analysis" / scope / "growth_data.csv"  # scope-door-exempt: template copy
        if not p.exists():
            return pl.DataFrame()
        df = pl.read_csv(p)
        # Every metric the sidebar offers. A column a run left wholly blank is
        # read as String, and the cast turns it into nulls rather than a crash.
        for col in (
            "growth_rate", "growth_rate_all_windows",
            "growth_rate_biomass_weighted_positive_only",
            "growth_rate_biomass_weighted_all_windows",
            "growth_rate_biomass_weighted_whole_channel",
            "growth_rate_cell_number_all_windows",
        ):
            if col in df.columns:
                df = df.with_columns(pl.col(col).cast(pl.Float64, strict=False))
        if "position" in df.columns:
            df = df.with_columns(pl.col("position").cast(pl.String))
        if "channel" in df.columns:
            df = df.with_columns(pl.col("channel").cast(pl.String))
        return df

    def load_factors_profile(experiment_path) -> dict:
        """``factors.json`` — the resolved factors and their role bindings."""
        if experiment_path is None:
            return {}
        p = experiment_path / "Growth_rates_analysis" / "factors.json"
        if not p.exists():
            return {}
        try:
            with open(p) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def load_factors_table(experiment_path) -> pl.DataFrame:
        """``factors.csv`` — one row per position, one column per factor.

        Falls back to the legacy ``cm_concentrations.csv`` (a pre-F2 run wrote
        only that), reshaped to the same ``position`` + ``Cm`` shape so the
        caller needs no second code path.
        """
        if experiment_path is None:
            return pl.DataFrame()
        root = experiment_path / "Growth_rates_analysis"
        for name in ("factors.csv", "cm_concentrations.csv"):
            p = root / name
            if not p.exists():
                continue
            try:
                df = read_level_csv(p, all_levels=True, infer_schema_length=None)
            except Exception:  # noqa: BLE001 - besteffort
                continue
            if "Pos" in df.columns:
                df = df.rename({"Pos": "position"})
            if "position" in df.columns:
                df = df.with_columns(pl.col("position").cast(pl.String))
            return df
        return pl.DataFrame()

    #: A copy of io.scopes.WHOLE_CHAMBER (a template cannot import FriendChip).
    _WHOLE = "whole_chamber"  # scope-door-exempt: template copy

    def analysis_subdir(experiment_path, name: str, scope: str = _WHOLE):
        """A copy of io.scopes.find_analysis_dir: ``<scope>/<name>/``, present or
        not. A root ``<name>/`` left by a tree analysed before the scope layout is
        never read, as by every stage and the warehouse."""
        return experiment_path / "Growth_rates_analysis" / scope / name

    def glob_through_splits(directory, pattern: str) -> list:
        """``directory.rglob(pattern)``, entering a split folder that is a link.

        pathlib's ``**`` never enters a symlinked directory (on Python 3.11 and
        3.12 always, on later versions by default), so a split folder linked
        in from elsewhere read as missing. The directory's own
        matches, then each child folder's (``is_dir`` follows a link) searched
        recursively: on a tree of real folders, the same files as ``rglob``.
        Paths stay as found, never resolved, so a split is named by its folder.
        """
        if not directory.is_dir():
            return []
        found = list(directory.glob(pattern))
        for sub in directory.iterdir():
            if sub.is_dir():
                found.extend(sub.glob(f"**/{pattern}"))
        return sorted(found)

    def find_tables(directory, filename: str, scope: str = _WHOLE) -> list:
        """Every copy of ``filename`` under ``directory``: flat, then per-split.

        A split experiment writes ``<analysis>/<split>/<stem>_<split><ext>`` and
        no flat file at all, so reading only the flat path found nothing (the one
        split output layout). Under a scope the name also
        carries the scope token before the split (``<stem>_whole_chamber_<split>``,
        ``<stem>_interface_5um_<split>`` for ``scope``'s own tree).
        """
        stem, _, ext = filename.rpartition(".")
        hits = []
        for flat in (f"{stem}_{scope}.{ext}", filename):
            if (directory / flat).is_file():
                hits.append((None, directory / flat))
                break
        if directory.is_dir():
            for sub in sorted(p for p in directory.iterdir() if p.is_dir()):
                # BOTH names, deliberately. The suffix is the current contract,
                # but every experiment processed before the runners applied it
                # has the bare name inside the split directory — constructing
                # only the suffixed name found nothing at all on those, which
                # emptied the single-cell / lineage-selection / interaction-model
                # tabs while their CSVs sat right there.
                for candidate in (
                    f"{stem}_{scope}_{sub.name}.{ext}", f"{stem}_{sub.name}.{ext}",
                    filename,
                ):
                    p = sub / candidate
                    if p.is_file():
                        hits.append((sub.name, p))
                        break
        return hits

    def read_tables(
        directory, filename: str, axis=None, scope: str = _WHOLE
    ) -> pl.DataFrame:
        """Concatenate every split's copy of a table, tagged with ``split``.

        With ``axis``, its level column keeps the text written (``read_level_csv``).
        ``scope`` is the scope token the file names carry (``directory`` is that
        scope's tree).
        """
        frames = []
        for split, path in find_tables(directory, filename, scope):
            try:
                df = read_level_csv(path, axis, infer_schema_length=None)
            except Exception:  # noqa: BLE001 - besteffort
                continue
            frames.append(df.with_columns(pl.lit(split or "").alias("split")))
        if not frames:
            return pl.DataFrame()
        return pl.concat(frames, how="diagonal_relaxed")

    def _sig_tags(path, sig_dir) -> tuple[str, str, str]:
        """``(split, metric, variant)`` from a significance file's own location.

        The metric is the filename token — ``all_windows`` or ``positive_only``
        — with the pre-2026-08-03 metric-first spelling (``growth_rate_…``,
        ``growth_rates_all_windows_…``) mapped onto the same two tokens.

        The split and the variant are the DIRECTORY, read as a path rather than
        as one name. `growth_significance` writes the level-0-normalised re-run
        under ``significance/<split>/normalized/``, so taking
        ``path.parent.name`` gave BOTH ``split-a/normalized`` and
        ``split-b/normalized`` the split ``normalized`` — one apparent split
        pooling two sequential conditions, with the real provenance gone and no
        normalisation identity left to select on. An unsplit
        experiment's ``significance/normalized/`` was likewise given a split
        that does not exist.
        """
        rel = path.parent.relative_to(sig_dir).parts
        normalised = bool(rel) and rel[-1] == "normalized"
        scope = rel[:-1] if normalised else rel
        split = scope[-1] if scope else ""
        metric = "all_windows" if "all_windows" in path.stem else "positive_only"
        return split, metric, "normalised" if normalised else "raw"

    def significance_group(stem, token, split):
        """The group a per-group significance table is of, from its file stem
        (``dunnett_GFP-Auxotroph_1_all_windows_whole_chamber_starveddrug``), else
        ``None``. The group follows ``<token>_`` and runs up to the metric
        (``positive_only``, ``all_windows`` or a spelled ``growth_rate…``
        column), the scope token or, after ``split`` is taken off the end, the
        end: a group token turns each non-alphanumeric run into ``_``
        (`cell_type_token`), so it is never cut at an underscore.
        The legacy metric-first ``growth_rate_tukey_GFP`` puts it last."""
        import re as _group_re

        if split and stem.endswith(f"_{split}"):
            stem = stem[: -len(split) - 1]
        m = _group_re.search(rf"(?:^|_){_group_re.escape(token)}_(.+)$", stem)
        if m is None:
            return None
        rest = m.group(1)
        cut = _group_re.search(
            r"_(?:positive_only|all_windows|growth_rate|whole_chamber|interface_)",
            rest,
        )
        return rest[: cut.start()] if cut else rest

    def load_significance(experiment_path, axis, scope=_WHOLE) -> dict:
        """Every significance table, tagged with ``split`` and ``metric``.

        The runner names its files ``<descriptor>_<metric-token>_<split>.csv``
        (``anova_results_positive_only_<split>.csv``); the globs here used to
        expect the older metric-FIRST spelling (``*_anova_results.csv``),
        matched nothing on any experiment processed since, and the tab read
        "Significance results not found" — a true-looking sentence about a
        stage that had run. Both spellings are
        accepted (naming-order-exempt: pre-2026-08-03 experiments on disk), and
        every split and metric is kept so the tab can choose rather than take
        the alphabetically first file.
        """
        if experiment_path is None:
            return {}
        sig_dir = analysis_subdir(experiment_path, "significance", scope)
        if not sig_dir.is_dir():
            return {}
        result = {}
        for pattern, key in (
            ("*anova_results*.csv", "growth_anova_results"),
            ("*significance_summary*.csv", "growth_significance_summary"),
            ("*effect_sizes_eta2*.csv", "growth_effect_sizes_eta2"),
            ("*kruskal_results*.csv", "kruskal_results"),
        ):
            frames = []
            for f in glob_through_splits(sig_dir, pattern):
                try:
                    df = read_level_csv(f, axis, infer_schema_length=None)
                except Exception:  # noqa: BLE001 - besteffort
                    continue
                split, metric, variant = _sig_tags(f, sig_dir)
                frames.append(df.with_columns(
                    pl.lit(split).alias("split"), pl.lit(metric).alias("metric"),
                    pl.lit(variant).alias("variant"),
                ))
            if frames:
                result[key] = with_level(
                    pl.concat(frames, how="diagonal_relaxed"), axis
                )
        for pattern, key, token in (
            ("*tukey*.csv", "tukey_hsd_results", "tukey"),
            ("*dunn_*.csv", "dunn_results", "dunn"),
            # Each dose against level 0: written only on a numeric
            # dose with a zero. `*dunn_*` cannot match `dunnett_`, and must not.
            ("*dunnett_*.csv", "dunnett_results", "dunnett"),
        ):
            frames = []
            for f in glob_through_splits(sig_dir, pattern):
                try:
                    df = read_level_csv(f, axis, infer_schema_length=None)
                except Exception:  # noqa: BLE001 - besteffort
                    continue
                # `tukey_GFP_positive_only_<split>` and the legacy
                # `growth_rate_tukey_GFP` both carry the group right after the
                # token (a mixed plate's `GFP-Auxotroph_1` whole).
                split, metric, variant = _sig_tags(f, sig_dir)
                _group = significance_group(f.stem, token, split)
                frames.append(df.with_columns(
                    pl.lit(_group or "unknown").alias("channel"),
                    pl.lit(split).alias("split"), pl.lit(metric).alias("metric"),
                    pl.lit(variant).alias("variant"),
                ))
            if frames:
                result[key] = with_level(
                    pl.concat(frames, how="diagonal_relaxed"), axis
                )
        return result

    return (
        load_config,
        load_factors_profile,
        load_factors_table,
        load_growth_data,
        load_significance,
        analysis_subdir,
        find_tables,
        glob_through_splits,
        prescope_growth_table,
        read_tables,
    )


@app.cell(hide_code=True)
def _(
    add_level_column,
    axis_from_profile,
    experiment_path,
    load_config,
    load_factors_profile,
    load_factors_table,
    load_growth_data,
    load_significance,
    scope_select,
):
    config = load_config(experiment_path)
    factors_profile = load_factors_profile(experiment_path)
    axis = axis_from_profile(factors_profile)
    factors_df = load_factors_table(experiment_path)
    growth_df = add_level_column(
        load_growth_data(experiment_path, scope_select.value), factors_df, axis
    )
    significance = load_significance(experiment_path, axis, scope_select.value)
    return axis, config, factors_df, factors_profile, growth_df, significance


@app.cell(hide_code=True)
def _(
    config, declared_exclusions, dose_view_of, factors_df, factors_profile,
    growth_df, pl, position_number,
):
    #: The dose the dose-response tab draws and fits: the factor
    #: bound to `analysis.factors.dose`, and the grouping level each curve is
    #: fitted within, as `growth_model` fits one experiment. The
    #: levels are counted on the scope's table before the sparse and coupled
    #: gates, as the runner counts them, without the positions the user
    #: declared excluded. The declaration is read as the sparse
    #: gate reads it: the config's, else the table's own `declared_excluded`
    #: flags where the runners would refuse the config's.
    try:
        _declared = set(declared_exclusions(config))
    except ValueError:
        _declared = (
            {
                n for n in (
                    position_number(p) for p in growth_df.filter(
                        pl.col("declared_excluded").cast(pl.String)
                        .str.to_lowercase().is_in(["true", "1", "yes"])
                    )["position"].to_list()
                ) if n is not None
            }
            if "declared_excluded" in growth_df.columns else set()
        )
    dose_view = dose_view_of(
        factors_profile, factors_df, growth_df, declared=_declared
    )
    return (dose_view,)


@app.cell(hide_code=True)
def _(alt, cell_type_label_expr, growth_df):
    #: The legend and facet-header door: every entry names its cell type as the
    #: Cell types control does (`cell_type_label`), over the names the preset
    #: spells AND the growth table's own channels, so a channel the preset does
    #: not name is not a bare fluorophore in the legend while the control calls
    #: it "role not declared". Call sites pass only the preset.
    _page_channels = tuple(sorted(
        str(c) for c in growth_df["channel"].drop_nulls().unique().to_list()
    )) if "channel" in growth_df.columns else ()

    def cell_type_legend(preset, title="Cell type", channels=_page_channels, **kwargs):
        """The legend of a ``channel:N`` colour: entries name the cell type."""
        return alt.Legend(
            title=title, labelExpr=cell_type_label_expr(preset, channels), **kwargs
        )

    def cell_type_header(preset, title="Cell type", channels=_page_channels, **kwargs):
        """The header of a ``channel:N`` facet: each panel names its cell type."""
        return alt.Header(
            title=title, labelExpr=cell_type_label_expr(preset, channels), **kwargs
        )

    return cell_type_header, cell_type_legend


# ─── The colour binding — read from the experiment, never picked ─────────────
@app.cell(hide_code=True)
def _(
    CHANNEL_COLORS,
    config,
    config_phase_is_the_cells,
    experiment_path,
    growth_df,
    json,
    phase_cells_colour,
    phase_is_the_cells,
    position_name,
    preset_hex,
):
    #: WHICH CHANNEL IS WHICH CELL TYPE — the binding every colour, legend and
    #: the Cell-types control follow. Read, in `resolve_expt_config`'s order:
    #: the config's explicit override (`growth_significance.expt_config`, then
    #: `general.experiment_type`), else the identity record `growth_analysis`
    #: writes (`cell_identity.json`, the door's answer), else no
    #: binding — green/red, "role not declared". The template no longer parses
    #: the sample sheet itself: an analysis without the record is
    #: told to re-run `growth_analysis`.
    #: There used to be a dropdown here that let a reader pick which channel was
    #: the prototroph: the opposite of a binding read from the data.
    _cfg = config or {}
    _declared = str(
        ((_cfg.get("growth_significance") or {}).get("expt_config"))
        or ((_cfg.get("general") or {}).get("experiment_type"))
        or ""
    ).strip()
    _notes = []
    _record = None
    try:
        _rp = experiment_path / "Growth_rates_analysis" / "cell_identity.json"
        _record = json.loads(_rp.read_text(encoding="utf-8")) if _rp.is_file() else None
    except (OSError, ValueError):
        _record = None
    # Positions whose cell types sit on different channels, from the record's
    # per-position tables (the runner warns about the same plate).
    _groups = {}
    for _pos, _cells in sorted(
        ((_record or {}).get("positions") or {}).items(), key=lambda kv: int(kv[0])
    ):
        _sig = ", ".join(
            f"{_c.get('label')} on {_ch}" for _ch, _c in sorted(_cells.items())
        )
        _groups.setdefault(_sig, []).append(int(_pos))
    _from_record = str(((_record or {}).get("experiment") or {}).get("preset") or "")
    if len(_groups) > 1:
        _notes.append(
            "Positions disagree about which channel carries which cell type ("
            + "; ".join(
                f"{s}: " + ", ".join(position_name(n) for n in ps)
                for s, ps in _groups.items()
            )
            + f") — coloured by the most common, `{_from_record or 'none'}`; a "
            "channel's pooled statistics mix strains."
        )
    if _declared:
        # An unknown value is NAMED below (the note), never silently replaced.
        colour_preset = CHANNEL_COLORS.get(_declared) and _declared or "default"
        _source = (
            "`growth_significance.expt_config`"
            if (_cfg.get("growth_significance") or {}).get("expt_config")
            else "`general.experiment_type`"
        )
        if _declared not in CHANNEL_COLORS:
            _notes.append(
                f"{_source} is `{_declared}`, not one of "
                f"{', '.join(k for k in CHANNEL_COLORS if k != 'default')} — no "
                "binding, so the fluorophore colours."
            )
        elif _from_record and _from_record != _declared:
            _notes.append(
                f"{_source} (`{_declared}`) contradicts the sample sheet "
                f"(`{_from_record}`); the config wins, as in the runners' figures."
            )
    elif _record is not None:
        # THE DOOR's answer: what `growth_analysis` resolved from the
        # sheet, written beside factors.json. A known preset by name; any other
        # vocabulary as its own per-channel table.
        _name = str((_record.get("experiment") or {}).get("preset") or "")
        _table = (_record.get("experiment") or {}).get("channels") or {}
        colour_preset = (
            _name if _name in CHANNEL_COLORS and _name != "default"
            else (_table or "default")
        )
        _source = "the identity record (`cell_identity.json`)"
        _reasons = _record.get("unbound_reasons") or {}
        if _reasons:
            _notes.extend(
                f"The sample sheet does not bind {position_name(n)}: {why}."
                for n, why in sorted(_reasons.items(), key=lambda kv: int(kv[0]))
            )
        elif _record.get("unbound"):
            _notes.append(
                "The sample sheet does not bind position(s) "
                + ", ".join(position_name(n) for n in _record["unbound"])
                + " (a strain naming no acquired channel, or counts that disagree) "
                "— fix the sheet, or add a `Channel` column."
            )
    else:
        colour_preset, _source = "default", ""
        _notes.append(
            "This analysis predates the identity record — re-run `growth_analysis` "
            "to write `Growth_rates_analysis/cell_identity.json`, which is where "
            "the cell types come from."
        )
    _shown = (
        ", ".join(f"{v.get('label')} on {k}" for k, v in colour_preset.items())
        if isinstance(colour_preset, dict) else colour_preset
    )
    colour_binding_note = (
        f"Colours follow the cell type: `{_shown}` from {_source}."
        if colour_preset != "default" and _source else
        "No cell-type binding declared — channels keep their fluorophore "
        "colours (green / red), labelled *role not declared*."
    ) + "".join(f"\n\n⚠ {n}" for n in _notes)

    #: Phase is the cells when the growth table holds no other channel (a
    #: label-free or reporter experiment): the runners then draw it in the cells'
    #: colour (`phase_cells_colour`), and beside coloured strains in the chamber
    #: average's grey (`preset_hex`).
    _table_channels = (
        growth_df["channel"].drop_nulls().unique().to_list()
        if "channel" in growth_df.columns else []
    )
    # The table's channels, else (an empty scope table) the config's, as the
    # runners decide.
    phase_is_cells = (
        phase_is_the_cells(_table_channels) if _table_channels
        else config_phase_is_the_cells(config)
    )
    cells_colour, _unread = phase_cells_colour(config)
    if phase_is_cells:
        colour_binding_note += (
            "\n\nPhase is the only growth channel, so it is the cells, drawn in "
            "their colour as in the runners' figures."
        )
        if _unread:
            colour_binding_note += (
                f"\n\n⚠ The Movies colour `{_unread}` is not a colour FriendChip "
                "reads: Phase is drawn in the colour preset's colour, as in the "
                "runners' figures."
            )

    def channel_hex(channel, preset="default"):
        """The colour every chart draws ``channel`` in under ``preset``:
        `preset_hex`, except Phase when it is the cells (`phase_is_cells`),
        which takes the cells' colour (`cells_colour`)."""
        if phase_is_cells and str(channel).lower() == "phase":
            return cells_colour
        return preset_hex(channel, preset)

    return cells_colour, channel_hex, colour_binding_note, colour_preset, phase_is_cells


# ─── Sidebar — the shared controls ───────────────────────────────────────────
@app.cell(hide_code=True)
def _(
    cell_type_label,
    colour_preset,
    config,
    dose_split_tokens,
    experiment_path,
    growth_df,
    mo,
    position_name,
    re,
):
    #: THE SPLIT — one condition of the timelapse, never pooled with another.
    #: Every growth view reads one split at a time: reading `growth_data.csv`
    #: whole would average every split's rows into one ridgeline, one
    #: dose-response and one Greulich fit.
    #: Named by the growth table's `split_label` — the SANITISED token every
    #: analysis directory and filename carries (`Split A` → `split-a`). The
    #: `Tracking/` tree keeps the config's own spelling, so it is only consulted
    #: when there is no growth table yet, and the Track tab matches it
    #: case-insensitively. The sources are tried in turn, never unioned: a
    #: union would list one split twice (as typed and as its token), and a
    #: figure directory such as `significance/<split>/normalized/` as a split.
    _splits: set[str] = set()
    if "split_label" in growth_df.columns:
        _splits |= {
            str(s) for s in growth_df["split_label"].drop_nulls().unique().to_list()
            if str(s).strip()
        }
    if not _splits:
        # No growth table yet (or one written before `split_label` existed):
        # the config's declaration, sanitised the way the runners do it.
        _splits |= {
            t for t in (
                re.sub(r"[^a-z0-9]+", "-", str(e.get("name", "")).strip().lower()).strip("-")
                for e in ((config.get("splits") or {}).get("split_ranges") or [])
                if isinstance(e, dict)
            ) if t
        }

    def _tracking_split_names(tracking):
        """The split folders under `Tracking/PosNN/<Channel>/`, lower-cased: each
        child holding a `lineage/`, except a hidden one and every name that is
        never a split. A `lineage --test` run on an unsplit experiment writes
        `<Channel>/Verifications/lineage/` exactly where a split would sit, and
        this walk listed it as a split. The set is COPIED from
        `friendchip.io.splits.CHANNEL_SPLIT_EXCLUDES` (a template cannot import
        FriendChip) and held to it by `test_notebook_templates`. On a channel
        tracked over the whole movie the splits are the folders growth_analysis
        cut them into, `lineage/splits/<split>/`."""
        CHANNEL_SPLIT_EXCLUDES = frozenset({
            "lineage", "tracking_output", "tracking_output_backup", "masks",
            "Verifications",
        })
        if tracking is None or not tracking.is_dir():
            return set()
        names = set()
        for pos_dir in (p for p in tracking.iterdir() if p.is_dir()):
            for ch_dir in (p for p in pos_dir.iterdir() if p.is_dir()):
                for sub in (p for p in ch_dir.iterdir() if p.is_dir()):
                    if sub.name.startswith(".") or sub.name in CHANNEL_SPLIT_EXCLUDES:
                        continue
                    # lineage-door-exempt: template copy (cannot import FriendChip)
                    if (sub / "lineage").is_dir():
                        names.add(sub.name.lower())
                # lineage-door-exempt: template copy (cannot import FriendChip)
                cuts = ch_dir / "lineage" / "splits"
                if cuts.is_dir():
                    names |= {
                        p.name.lower() for p in cuts.iterdir()
                        if p.is_dir() and not p.name.startswith(".")
                    }
        return names

    if not _splits and experiment_path is not None:
        _splits |= _tracking_split_names(experiment_path / "Tracking")
    _split_options = sorted(_splits)
    split_title = f"Split ({len(_split_options)} available)"

    def _default_split(options, dose_tokens):
        """The split the dropdown opens on: the first option (in the dropdown's
        sorted order) that is a declared DOSE split, else the first option;
        None when there is none. A declared dose split is where a dose label
        means something, so that is where a reader starts."""
        dose = {str(t) for t in (dose_tokens or ()) if str(t)}
        return next((o for o in options if o in dose), options[0] if options else None)

    #: The declaration is `analysis.factors.dose_splits`, read through the
    #: notebook's copy of the runners' resolver (`dose_split_tokens`, the same
    #: sanitising the growth table's `split_label` carries). Not declared →
    #: no dose split known, and the first split opens.
    split_select = mo.ui.dropdown(
        # `(unsplit)` stays reachable beside the splits: an unsplit run's flat
        # copy is shown only there, never under a split.
        options=[*_split_options, "(unsplit)"],
        value=_default_split(_split_options, dose_split_tokens(config)) or "(unsplit)",
        label="",
    )
    _positions = (
        sorted(growth_df["position"].drop_nulls().unique().to_list(),
               key=lambda p: (len(str(p)), str(p)))
        if "position" in growth_df.columns else []
    )
    position_title = f"Positions ({len(_positions)} with growth data)"
    # Shown by name (a chamber's 10402 is `Pos04-02`); `.value` is
    # still the numbers as text, which every panel filters `position` by.
    _position_options = {
        (position_name(p) if str(p).isdigit() else str(p)): str(p) for p in _positions
    }
    position_multiselect = mo.ui.multiselect(
        options=_position_options, value=list(_position_options), label="",
    )
    #: CELL TYPES, not channels: each option names the cell type
    #: the experiment's binding puts on a channel ("Prototroph (GFP)") and maps
    #: back to that channel, so `.value` is still a list of channel names.
    _channels = (
        sorted(growth_df["channel"].drop_nulls().unique().to_list())
        if "channel" in growth_df.columns else []
    )
    _ORDER = {"Prototroph": 0, "Auxotroph": 1, "Auxotroph 1": 1, "Auxotroph 2": 2}
    _celltypes = dict(sorted(
        ((cell_type_label(c, colour_preset), str(c)) for c in _channels),
        key=lambda kv: (_ORDER.get(kv[0].split(" (")[0], 3), kv[0]),
    ))
    celltype_title = "Cell types"
    channel_multiselect = mo.ui.multiselect(
        options=_celltypes, value=list(_celltypes), label="",
    )
    #: The growth metrics `growth_data.csv` carries — the same choice, in the
    #: same words, as the two study explorers (`GrowthMetricOptionsTests`).
    #: The two REPORTED trajectories come first and stay the default; the rest
    #: are checks beside them, never replacements. The
    #: biomass-weighted rates weight each window by the cell's area; the
    #: whole-channel one is the same over EVERY cell of the channel (not
    #: proximity-filtered), and the cell-number rate is that minus the drift of
    #: the mean cell area — so only those two differ by cell-size drift alone.
    #: An option whose column this table lacks (a run from before it) is not
    #: offered.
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
    _metric_options = {
        label: col for label, col in _GROWTH_METRICS.items()
        if col in growth_df.columns
    } or dict(list(_GROWTH_METRICS.items())[:1])
    metric_title = "Growth metric"
    metric_select = mo.ui.dropdown(
        options=_metric_options, value=next(iter(_metric_options)), label="",
    )
    return (
        celltype_title, channel_multiselect, metric_select, metric_title,
        position_multiselect, position_title, split_select, split_title,
    )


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

    def sparse_threshold(config):
        """`min_cells_per_frame`: THE threshold, from the experiment's own config.

        `is None`, not `or`: a user's 0 turns the gate off and must survive.
        """
        section = (config or {}).get("growth_analysis") or {}
        raw = section.get("min_cells_per_frame") if isinstance(section, dict) else None
        return MIN_CELLS_PER_FRAME if raw is None else float(raw)

    def declared_exclusions(config):
        """COPY of `declared_exclusions`: `{position number:
        reason}` from `growth_analysis.excluded_positions`. Raises ValueError,
        with the runners' message, on anything they refuse — a blank reason, a
        position named twice or not selected, a chamber written by its old
        shown name (`Pos02.2`). A selected image cut into chambers selects its
        chambers (`with_chambers`), and an image's entry excludes its
        chambers. `SparseGateParityTests` holds it to production."""
        import re as _position_re

        name = "growth_analysis.excluded_positions"
        form = f'{name} is a list of {{"position": "Pos02", "reason": "<why>"}}'

        def _shown_refusal(v):
            # `shown_chamber_refusal`: `Pos02.2` would read as position 2.
            if not isinstance(v, str) or not _position_re.match(
                r"(?i)^\s*pos(ition)?\s*\d+\.\d+\s*$", v
            ):
                return None
            image, _dot, k = v.strip().rpartition(".")
            number = position_number(image)
            write = None
            if number is not None and 0 < number <= 99 and 0 < int(k) <= 99:
                write = position_name(10000 + number * 100 + int(k))
            hint = f"write {write}" if write else "write the chamber's name (PosNN-kk)"
            return (
                f"{v.strip()!r} is not a position name: {hint} "
                "(chamber k of PosNN is PosNN-kk)"
            )

        def _chambers_of(cfg):
            # `chambered_images`: a `crop_stabilisation.positions` entry is a
            # chamber when its `source` is the image its name is cut from.
            crop = (cfg or {}).get("crop_stabilisation")
            entries = crop.get("positions") if isinstance(crop, dict) else None
            out = {}
            for key in sorted(entries if isinstance(entries, dict) else {},
                              key=lambda n: (position_number(n) or 0, str(n))):
                entry = entries[key]
                if not isinstance(entry, dict) or entry.get("source") in (None, ""):
                    continue
                source = str(entry["source"]).strip()
                number, src = position_number(key), position_number(source)
                image, k = divmod((number or 0) - 10000, 100)
                if (number is not None and number >= 10000 and 0 < image <= 99
                        and 0 < k <= 99 and src == image and source.startswith("Pos")
                        and position_name(number) == str(key)):
                    out.setdefault(position_name(src), []).append(str(key))
            return out

        section = (config or {}).get("growth_analysis")
        raw = section.get("excluded_positions") if isinstance(section, dict) else None
        if raw is None:
            return {}
        if not isinstance(raw, list):
            raise ValueError(f"{form}; got {type(raw).__name__}")
        out = {}
        for i, entry in enumerate(raw):
            if not isinstance(entry, dict):
                raise ValueError(f"{form}; entry {i} is {entry!r}")
            if (shown := _shown_refusal(entry.get("position"))) is not None:
                raise ValueError(f"{name}: {shown}")
            pos = position_number(entry.get("position", ""))
            if pos is None:
                raise ValueError(
                    f"{form}; entry {i} names no position: {entry.get('position')!r}"
                )
            reason = entry.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError(
                    f"{name}: {position_name(pos)} has no reason. A reason is "
                    "required — it is what every report and figure says about the "
                    "exclusion."
                )
            if pos in out:
                raise ValueError(f"{name} names {position_name(pos)} twice")
            out[pos] = " ".join(reason.split())
        chambers = _chambers_of(config)
        positions = (config or {}).get("positions")
        sel = positions.get("selected") if isinstance(positions, dict) else None
        names = []
        for p in sel if isinstance(sel, list) else []:
            for each in chambers.get(str(p), [str(p)]):
                if each not in names:
                    names.append(each)
        selected = sorted({
            n for n in (position_number(p) for p in names) if n is not None
        })
        # `_hand_images_to_chambers`: an image cut into
        # chambers is its chambers. Each SELECTED chamber (every one when none
        # is selected) without an entry of its own takes the image's reason,
        # verbatim, and the image's entry goes; with none of its chambers
        # selected the image's entry stays, refused below by its own name.
        declared = dict(out)
        for image, cut in chambers.items():
            image_n = position_number(image)
            if image_n is None or image_n not in out:
                continue
            numbers = [n for n in (position_number(c) for c in cut) if n is not None]
            if selected and not any(n in selected for n in numbers):
                continue
            image_reason = out.pop(image_n)
            for n in numbers:
                if n not in declared and (not selected or n in selected):
                    out[n] = image_reason
        unknown = sorted(p for p in out if selected and p not in selected)
        if unknown:
            raise ValueError(
                f"{name} names "
                + ", ".join(position_name(p) for p in unknown)
                + ", not one of this experiment's positions ("
                + ", ".join(position_name(p) for p in selected) + ")"
            )
        return out

    def dose_split_tokens(config):
        """COPY of `dose_splits`: `analysis.factors.dose_splits` as
        the split tokens every analysis writes (`sanitize_split_label`), sorted;
        empty = UNKNOWN, which couples nothing. `SparseGateParityTests` holds it
        to production."""
        import re as _split_re

        raw = (((config or {}).get("analysis") or {}).get("factors") or {}).get(
            "dose_splits"
        ) or []
        out = set()
        for v in raw:
            if not str(v).strip():
                continue
            text = str(v).strip().lower()
            if not _split_re.search(r"[a-z0-9]", text):
                continue
            parts = _split_re.split(r"[^a-z0-9+-]+", text)
            while parts and not parts[0]:
                parts.pop(0)
            while parts and not parts[-1]:
                parts.pop()
            if "-".join(parts):
                out.add("-".join(parts))
        return tuple(sorted(out))

    return declared_exclusions, dose_split_tokens, sparse_channel_gate, sparse_threshold


@app.cell(hide_code=True)
def _(
    cell_type_label,
    colour_preset,
    config,
    declared_exclusions,
    dose_split_tokens,
    experiment_path,
    growth_df,
    json,
    mo,
    pl,
    position_multiselect,
    position_name,
    sparse_channel_gate,
    sparse_threshold,
    split_select,
):
    def split_rows(df, want):
        """``(rows, reason)``: ``df``'s rows of the split token ``want`` ("" is
        the unsplit run's), and why there are none, else ``None``.

        A table names its split as `split_label` (growth_data.csv) or `split`
        (every per-analysis table `read_tables` concatenates; "" for the flat
        copy an unsplit run left at the analysis root). The reason is
        ``"flat"`` when a split is wanted and the table holds the unsplit
        run's flat copy but no row of that split: that copy is never shown
        under a split, since splits are sequential media switches and it pools
        them (user decision); ``"per_split"`` when the unsplit run's
        rows are wanted and the table holds only splits'; ``"other"`` when it
        holds other splits only. A table with no split column is all rows.
        """
        if df is None or df.is_empty():
            return df, None
        col = next((c for c in ("split_label", "split") if c in df.columns), None)
        if col is None:
            return df, None
        rows = df.filter(pl.col(col).cast(pl.String).fill_null("") == want)
        if not rows.is_empty():
            return rows, None
        tokens = {str(t or "") for t in df[col].unique().to_list()}
        if want and "" in tokens:
            return rows, "flat"
        return rows, ("per_split" if not want else "other")

    def for_split(df):
        """Narrow a table to the sidebar's split — the ONE door for it
        (`split_rows`). Under a split, a table that exists only as an unsplit
        run's flat copy is NOT shown: the rows are none, and `split_note` says
        why; under ``(unsplit)`` that copy is shown."""
        want = "" if split_select.value == "(unsplit)" else str(split_select.value)
        return split_rows(df, want)[0]

    def split_note(*tables, what="table", view=None):
        """A callout saying why `for_split` left the first of ``tables`` that it
        emptied with nothing, else ``None``: a panel shows it in place of its
        own "not found" message, which would send the reader to re-run a stage
        that has run.

        With ``view``, the note names the picker's View the table fills, for a
        tab whose other views are still drawn: a note about a table the reader
        cannot see, beside views it does not touch, read as if it were about
        them.
        """
        want = "" if split_select.value == "(unsplit)" else str(split_select.value)
        for df in tables:
            _rows, why = split_rows(df, want)
            if why is None:
                continue
            col = next(c for c in ("split_label", "split") if c in df.columns)
            held = sorted({str(t) for t in df[col].fill_null("").to_list() if str(t)})
            if view is not None:
                where = f"split `{want}`" if want else "`(unsplit)`"
                lead = f"The `{view}` view is not offered under {where}: its table "
                if why == "flat":
                    text = lead + (
                        "exists only as the flat copy an unsplit run left at the "
                        "analysis root"
                        + (f" (and for split(s) {', '.join(f'`{t}`' for t in held)})"
                           if held else "")
                        + ", which is not shown under a split, since it pools "
                        "them. Re-run the stage with the splits declared, or pick "
                        "`(unsplit)` to see that copy."
                    )
                elif why == "per_split":
                    text = lead + (
                        "exists per split only ("
                        + ", ".join(f"`{t}`" for t in held)
                        + "): pick one of them in the sidebar to see it."
                    )
                else:
                    text = lead + (
                        "was written for " + ", ".join(f"`{t}`" for t in held)
                        + " only."
                    )
                return mo.callout(mo.md(text), kind="warn")
            if why == "flat":
                text = (
                    f"No per-split {what} exists for split `{want}`: only the flat "
                    "copy an unsplit run left at the analysis root"
                    + (f" (and split(s) {', '.join(f'`{t}`' for t in held)})"
                       if held else "")
                    + ", which is not shown under a split, since it pools them. "
                    "Re-run the stage with the splits declared, or pick "
                    "`(unsplit)` to see that copy."
                )
            elif why == "per_split":
                text = (
                    f"This {what} exists per split only ("
                    + ", ".join(f"`{t}`" for t in held)
                    + "): pick one of them in the sidebar."
                )
            else:
                text = (
                    f"No {what} for split `{want}`; it was written for "
                    + ", ".join(f"`{t}`" for t in held) + " only."
                )
            return mo.callout(mo.md(text), kind="warn")
        return None

    def narrow(df):
        """`for_split`, then the chosen positions where the table has them."""
        df = for_split(df)
        if df is None or df.is_empty() or "position" not in df.columns:
            return df
        return df.filter(pl.col("position").cast(pl.String).is_in(position_multiselect.value))

    #: THE SPARSE-CHANNEL GATE, at the one door every level view reads
    #: (`growth_view`: the ridgelines, the dose–response means, the Greulich
    #: fit). A position × channel below the experiment's own
    #: `growth_analysis.min_cells_per_frame` is not a replicate of its level, and
    #: the runners leave it out of every level statistic; so does this. It is
    #: NAMED in the sidebar, never dropped in silence. A position the
    #: user DECLARED excluded (`growth_analysis.excluded_positions`)
    #: leaves through the same door, named with its reason; a declaration the
    #: runners would refuse is said, and the table's own flags stand in.
    sparse_min_cells = sparse_threshold(config)
    try:
        _declared_map, _declared_error = declared_exclusions(config), ""
    except ValueError as _exc:
        _declared_map, _declared_error = None, str(_exc)
    _rows = []
    for _r in growth_df.iter_rows(named=True):
        _p = _r.get("position")
        if isinstance(_p, str) and _p.strip().isdigit():
            _r = {**_r, "position": int(_p)}
        _rows.append(_r)
    #: THE COUPLED GATE: in a split the experiment declared a dose
    #: split (`analysis.factors.dose_splits`), a prototroph + auxotroph position
    #: whose either strain is below the gate leaves for BOTH, as in every runner.
    #: The roles are the identity record's (`cell_identity.json`: the sample
    #: sheet's, never the fluorophore's); no record, or no declared dose split,
    #: couples nothing and the note says so.
    try:
        _rp = experiment_path / "Growth_rates_analysis" / "cell_identity.json"
        _rec = json.loads(_rp.read_text(encoding="utf-8")) if _rp.is_file() else None
    except (OSError, ValueError):
        _rec = None
    _roles = {
        int(_p): {str(_ch): str((_c or {}).get("role") or "") for _ch, _c in _cells.items()}
        for _p, _cells in ((_rec or {}).get("positions") or {}).items()
    }
    _dose = dose_split_tokens(config)
    _has_pair = any(
        sorted(_v.values()).count("prototroph") == 1 and "auxotroph" in _v.values()
        for _v in _roles.values()
    )
    _keep, sparse_dropped, _reason, _applied, declared_dropped, coupled_dropped = sparse_channel_gate(
        _rows, growth_df.columns, sparse_min_cells, _declared_map, _roles, _dose
    )
    _nc_keep, _, _, _, _, _ = sparse_channel_gate(
        _rows, growth_df.columns, sparse_min_cells, _declared_map, {}, ()
    )
    growth_gated = (
        growth_df.filter(pl.Series(_keep, dtype=pl.Boolean))
        if _keep and not all(_keep) else growth_df
    )
    #: What the gate LEAVES OUT, said once and tidily (the
    #: shape of `study_explore.py`'s note): one summary line, the detail in an
    #: accordion — declared exclusions grouped by reason with positions as
    #: ranges ("Pos06–10"), sparse chambers grouped by split with their cell
    #: type and count. Built from the ROWS the gate kept or dropped: the gate
    #: run with its count threshold OFF drops the declared rows alone, so the
    #: sparse ones are the rest. `sparse_channel_gate` (a parity copy) is
    #: untouched and its label strings are not re-parsed.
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

    _decl_keep = (
        sparse_channel_gate(_rows, growth_df.columns, 0, _declared_map)[0]
        if declared_dropped else [True] * len(_rows)
    )
    _by_reason: dict[str, set[int]] = {}
    _sparse: dict[str, dict[tuple[int, str], float]] = {}
    _coupled: dict[str, dict[tuple[int, str], float]] = {}
    for _r, _k, _dk, _nk in zip(
        _rows, _keep or [True] * len(_rows), _decl_keep, _nc_keep or [True] * len(_rows)
    ):
        _n = _posnum(_r.get("position"))
        if _k or _n is None:
            continue
        if not _dk:
            _why = (_declared_map or {}).get(_n) or str(
                _r.get("declared_exclusion_reason") or "no reason recorded"
            )
            _by_reason.setdefault(_why, set()).add(_n)
            continue
        _cpf = _r.get("cells_per_frame_median")
        # Kept by the count alone, so it left for its PARTNER's count.
        (_sparse if not _nk else _coupled).setdefault(
            str(_r.get("split_label") or "(unsplit)"), {}
        )[
            (_n, cell_type_label(_r.get("channel"), colour_preset))
        ] = float(_cpf) if _cpf is not None else float("nan")
    _n_declared = len(set().union(*_by_reason.values())) if _by_reason else 0
    _n_sparse = sum(len(v) for v in _sparse.values())
    _n_coupled = sum(len(v) for v in _coupled.values())
    _views = "the Growth Rate Distributions and Dose–response tabs"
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
                "**Declared exclusions** (`growth_analysis.excluded_positions`) — "
                "out of every runner's level statistics; the per-position views "
                "keep them, as the proof.\n\n"
                "| Positions | Reason |\n|---|---|\n"
                + "\n".join(
                    f"| {_ranges(ns)} | {_cell(why)} |"
                    for why, ns in sorted(_by_reason.items(), key=lambda kv: min(kv[1]))
                )
            )
        if _sparse:
            _details.append(
                f"**Sparse chambers** — {_reason or 'below the threshold'}, as "
                "every runner's level statistics.\n\n"
                "| Split | Chamber · cell type (cells/frame) |\n|---|---|\n"
                + "\n".join(
                    f"| {s} | " + ", ".join(
                        f"{position_name(n)} {lab} ({c:g})" if c == c else f"{position_name(n)} {lab}"
                        for (n, lab), c in sorted(cells.items())
                    ) + " |"
                    for s, cells in sorted(_sparse.items())
                )
            )
        if _coupled:
            _details.append(
                "**Partner below the gate** — in a declared dose split "
                "(`analysis.factors.dose_splits`) a pair whose either strain is "
                "below the threshold leaves for both, as every runner's level "
                "statistics; the chamber's own count is fine.\n\n"
                "| Split | Chamber · cell type (own cells/frame) |\n|---|---|\n"
                + "\n".join(
                    f"| {s} | " + ", ".join(
                        f"{position_name(n)} {lab} ({c:g})" if c == c else f"{position_name(n)} {lab}"
                        for (n, lab), c in sorted(cells.items())
                    ) + " |"
                    for s, cells in sorted(_coupled.items())
                )
            )
        sparse_note = mo.vstack([
            mo.callout(mo.md(
                f"Left out of {_views}: " + " · ".join(_parts) + "."
            ), kind="info"),
            mo.accordion({"Which, and why": mo.md("\n\n".join(_details))}),
        ], gap=0.3)
    elif _reason:
        sparse_note = mo.callout(mo.md(
            f"**Sparse-channel gate not applied:** {_reason}. The level views "
            "include every position × channel."
        ), kind="warn")
    elif not growth_df.is_empty() and sparse_min_cells <= 0:
        sparse_note = mo.md(
            "_Sparse-channel gate off (`growth_analysis.min_cells_per_frame` = 0)._"
        )
    else:
        sparse_note = mo.md("")
    if _parts and _reason and not _applied:
        sparse_note = mo.vstack([sparse_note, mo.callout(mo.md(
            f"**Sparse-channel gate not applied:** {_reason}."
        ), kind="warn")])
    if _has_pair and not _dose:
        sparse_note = mo.vstack([sparse_note, mo.callout(mo.md(
            "**Coupled gate not applied:** `analysis.factors.dose_splits` is not "
            "declared, so no split is known to carry the dose and a partner's "
            "count judges nothing (as in the runners)."
        ), kind="warn")], gap=0.3)
    if _declared_error:
        sparse_note = mo.vstack([mo.callout(mo.md(
            f"**`growth_analysis.excluded_positions` unreadable:** "
            f"{_declared_error}. The runners refuse it too; the table's own "
            "`declared_excluded` flags are used meanwhile."
        ), kind="danger"), sparse_note])
    growth_view = narrow(growth_gated)
    _growth_split = split_note(growth_gated, what="growth table")
    if _growth_split is not None:
        sparse_note = mo.vstack([_growth_split, sparse_note], gap=0.3)
    return for_split, growth_gated, growth_view, narrow, sparse_note, split_note


@app.cell(hide_code=True)
def _(
    celltype_title,
    channel_multiselect,
    colour_binding_note,
    experiment_path,
    experiment_path_input,
    growth_df,
    growth_view,
    metric_select,
    metric_title,
    mo,
    position_multiselect,
    position_title,
    prescope_growth_table,
    scope_select,
    scope_title,
    sparse_note,
    split_select,
    split_title,
):
    #: EVERY shared control lives here, docked beside the panels — the same
    #: chrome as the two study explorers, so a reader who knows one knows all
    #: three. Panel-specific controls (one position, a view, a correlation
    #: flavour) stay with their panel. Titles sit ABOVE their control as
    #: markdown: inline, the label takes the left column and the control is
    #: squeezed into what is left.
    def _field(title, elem):
        return mo.vstack([mo.md(f"**{title}**"), elem], gap=0.2)

    if experiment_path is None:
        status = mo.callout(mo.md("Enter an experiment directory to begin."), kind="info")
    elif growth_df.is_empty() and prescope_growth_table(experiment_path) is not None:
        # A tree analysed before the scope layout: nothing is read from its root
        # table, as by every stage.
        status = mo.callout(
            mo.md(
                f"`{experiment_path.name}` was analysed by an older FriendChip "
                f"version: its `growth_data.csv` sits at the `Growth_rates_analysis/` "
                f"root, before analysis scopes, and is not read. Re-analyse it: "
                f"`friendchip reanalyse --config <config>`."
            ), kind="warn",
        )
    elif growth_df.is_empty():
        status = mo.callout(
            mo.md(
                f"No `growth_data.csv` for scope `{scope_select.value}` under "
                f"`{experiment_path.name}` yet."
            ), kind="warn",
        )
    elif split_select.value != "(unsplit)" and "split_label" not in growth_df.columns:
        # A split experiment whose growth table predates `split_label`: the
        # per-analysis tabs are per split, the growth tabs CANNOT be — say so
        # rather than pool silently (splits are sequential media switches).
        status = mo.callout(
            mo.md(
                f"`growth_data.csv` carries no `split_label`, so the Growth Rate "
                f"Distributions and Dose–response tabs pool every split. Re-run "
                f"`friendchip growth_analysis` on `{experiment_path.name}`."
            ),
            kind="warn",
        )
    else:
        status = mo.md(
            f"`{experiment_path.name}` · **{len(growth_view):,}** of "
            f"{len(growth_df):,} growth rows selected"
        )
    mo.sidebar(
        [
            mo.md("## Experiment Explorer"),
            mo.md("*One experiment — every table under `Growth_rates_analysis/`.*"),
            _field("Experiment directory", experiment_path_input),
            status,
            sparse_note,
            mo.md("### Who"),
            _field(position_title, position_multiselect),
            _field(celltype_title, channel_multiselect),
            mo.md(f"_{colour_binding_note}_") if "⚠" not in colour_binding_note
            else mo.callout(mo.md(colour_binding_note), kind="warn"),
            mo.md("### What"),
            _field(scope_title, scope_select),
            mo.md(
                "_Scope sets the growth, dose–response, significance and depth "
                "views; "
                "the radius, partner-effect, single-cell, interaction-model, "
                "lineage-selection and data-quality tabs are whole-chamber "
                "analyses._"
            ) if scope_select.value != "whole_chamber" else mo.md(""),  # scope-door-exempt: template copy
            _field(split_title, split_select),
            _field(metric_title, metric_select),
        ],
        width="22rem",
    )
    return


@app.cell(hide_code=True)
def _(alt, axis):
    # One place that turns the resolved axis into plot text and an Altair
    # encoding. A figure must never name a factor the experiment is not grouped
    # by ([INV-22]), and a categorical level is NOT quantitative — encoding it
    # `:Q` is the same coercion that crashed six runners (the grouping axis may be
    # categorical).
    AXIS_LABEL = axis["label"]
    AXIS_SHORT = axis["short"]
    AXIS_NUMERIC = axis["numeric"]
    _LEVEL_FIELD = "level:Q" if AXIS_NUMERIC else "level:N"
    _LEVEL_SORT = None if AXIS_NUMERIC else (
        [str(v) for v in axis["levels"]] or "ascending"
    )
    #: Tick styling for a CATEGORICAL level: names are long (~44 chars for a strain
    #: pairing) and Vega's 90° fallback collides and truncates the distinguishing
    #: part. `split` wraps on the pack separator " + " (same token as
    #: `factors.PACK_SEP`), never a bare "+", which is legal inside a medium name.
    _LEVEL_AXIS = {
        "labelAngle": -30,
        "labelLimit": 400,
        "labelExpr": "split(datum.label, ' + ')",
    }

    def level_x(title=None, **kwargs):
        """The x encoding for the grouping level — the ONLY way to build one.

        **Every layer sharing an x scale must come from here.** A layered chart
        merges its layers' x scales, and one sibling built as a bare
        `alt.X("level:N")` drops the sort, so the whole chart silently reverts to
        alphabetical: measured, the Statistics tab drew three media in alphabetical
        order while every other tab drew them in the declared order. Nothing else
        may name the field, which is why `_LEVEL_FIELD`/`_LEVEL_SORT` are private.

        A categorical axis also gets readable ticks — see `_LEVEL_AXIS`.
        """
        if AXIS_NUMERIC:
            return alt.X(_LEVEL_FIELD, title=title or AXIS_LABEL, **kwargs)
        kwargs.setdefault("axis", alt.Axis(**_LEVEL_AXIS))
        return alt.X(
            _LEVEL_FIELD, title=title or AXIS_LABEL, sort=_LEVEL_SORT, **kwargs
        )

    def level_row(title=None, **kwargs):
        """The row-facet encoding for the grouping level — same door as `level_x`.

        A small-multiples view puts the level on the facet header rather than on
        x, and the header needs the SAME long-name treatment: a strain pairing
        is ~44 characters and Vega truncates it from the right, cutting off the
        very part that distinguishes one pairing from the next. Sharing `_LEVEL_AXIS`
        keeps one door for level text instead of two that drift apart.
        """
        header = alt.Header(
            labelAngle=0, labelAlign="left", labelBaseline="middle",
            labelLimit=_LEVEL_AXIS["labelLimit"],
            labelExpr=_LEVEL_AXIS["labelExpr"],
            title=title if title is not None else AXIS_LABEL,
        )
        kwargs.setdefault("header", header)
        if not AXIS_NUMERIC:
            kwargs.setdefault("sort", _LEVEL_SORT)
        return alt.Row(_LEVEL_FIELD, **kwargs)

    return AXIS_LABEL, AXIS_NUMERIC, AXIS_SHORT, level_row, level_x


@app.cell(hide_code=True)
def _(AXIS_NUMERIC, AXIS_SHORT, alt, axis, dose_view):
    #: The dose-response tab's axis. `DOSE_APART`: the experiment
    #: binds a dose apart from the grouping axis and it can be fitted, so the
    #: tab draws growth against the DOSE (`dose_x`, a number by the verdict)
    #: and fits it; otherwise it draws the grouping level as before, and the
    #: dose is that level. `DOSE_REFUSAL` is why neither normalising to zero
    #: nor the fit applies, in words the toggles and the tab show.
    DOSE_APART = bool(dose_view["apart"]) and dose_view["reason"] is None
    DOSE_AXIS = dose_view["axis"] if DOSE_APART else axis
    DOSE_SHORT = DOSE_AXIS["short"]
    if dose_view["apart"]:
        DOSE_REFUSAL = dose_view["reason"]
    else:
        DOSE_REFUSAL = None if AXIS_NUMERIC else f"{AXIS_SHORT} is categorical"
    #: The toggles' few words for it; the tab says the whole reason.
    if DOSE_REFUSAL is None:
        DOSE_NA = ""
    elif dose_view["apart"]:
        DOSE_NA = " (n/a — see the note above the chart)"
    else:
        DOSE_NA = f" (n/a — {DOSE_REFUSAL})"

    def dose_x(title=None, **kwargs):
        """The x encoding of the dose the tab fits, for every layer it draws
        when the dose is not the grouping axis (`level_x` otherwise)."""
        return alt.X("dose:Q", title=title or DOSE_AXIS["label"], **kwargs)

    return DOSE_APART, DOSE_AXIS, DOSE_NA, DOSE_REFUSAL, DOSE_SHORT, dose_x


# ─── Tab 1 — Overview ─────────────────────────────────────────────────────────
@app.cell(hide_code=True)
def _(
    AXIS_SHORT,
    axis,
    config,
    experiment_path,
    factors_profile,
    growth_df,
    mo,
    pl,
    position_name,
):
    def _overview():
        if experiment_path is None:
            return mo.callout(
                mo.md("Enter an experiment directory path above to begin."),
                kind="info",
            )

        positions_cfg = config.get("positions", {})
        selected_positions = positions_cfg.get("selected", [])
        channels = positions_cfg.get("channels", [])

        # growth_data.csv holds one row per position x channel x split, not one per
        # cell or track, so the tile counts rows and says so.
        n_rows = len(growth_df) if not growth_df.is_empty() else 0
        n_channels = (
            growth_df["channel"].n_unique()
            if "channel" in growth_df.columns
            else len(channels)
        )
        has_level = (
            not growth_df.is_empty()
            and "level" in growth_df.columns
            and growth_df["level"].is_not_null().any()
        )
        levels = (
            sorted(
                growth_df["level"].drop_nulls().unique().to_list(),
                key=lambda v: (isinstance(v, str), v),
            )
            if has_level
            else []
        )

        stats_row = mo.hstack(
            [
                mo.stat(value=str(len(selected_positions)), label="Positions"),
                mo.stat(value=str(n_channels), label="Channels"),
                mo.stat(value=str(len(levels)), label=f"{AXIS_SHORT} levels"),
                mo.stat(value=f"{n_rows:,}", label="Growth-table rows"),
            ],
            justify="start",
        )

        pos_level_content: object
        if has_level and "position" in growth_df.columns:
            pos_level = (
                growth_df
                .drop_nulls(subset=["level"])
                .group_by("position")
                .agg(pl.col("level").first())
                .sort(pl.col("position").cast(pl.Int64, strict=False).fill_null(999))
                .rename({"level": axis["label"]})
                # By name: a chamber's 10402 is `Pos04-02`.
                .with_columns(pl.col("position").map_elements(
                    lambda p: position_name(p) if str(p).isdigit() else str(p),
                    return_dtype=pl.String,
                ))
            )
            pos_level_content = mo.ui.table(pos_level, selection=None)
        else:
            pos_level_content = mo.md(
                f"*No position → {AXIS_SHORT} map loaded. It comes from "
                "`Growth_rates_analysis/factors.csv`, written by "
                "`friendchip growth_analysis` from the experiment's `Metadata.txt`.*"
            )

        # `factors.json` records every factor the sheet declared and which one is
        # bound to `group_by` — the axis every grouped plot below is drawn
        # against. Surfacing it is how a wrong binding gets noticed at all: a
        # collapsed axis is otherwise silent, and its warnings live only in a log.
        axis_note = mo.md(
            f"**Grouping axis:** `{axis['name']}` — "
            f"{'numeric' if axis['numeric'] else 'categorical'}"
            f"{', ' + str(len(levels)) + ' level(s)' if levels else ''}. "
            + (
                "Dose-response views (Greulich fit, normalise-to-zero) apply."
                if axis["numeric"]
                else "Dose-response views are skipped — a curve through level "
                     "names is not a weaker fit, it is a meaningless one."
            )
        )
        warnings = (factors_profile or {}).get("warnings") or []
        blocks: list[object] = [stats_row, axis_note]
        if warnings:
            blocks.append(mo.callout(
                mo.md("**Factor warnings**\n\n"
                      + "\n".join(f"- {w}" for w in warnings)),
                kind="warn",
            ))
        blocks += [
            mo.md(f"### Position → {AXIS_SHORT} map"),
            pos_level_content,
            mo.accordion({
                "Raw config (friendchip_config.json)": mo.json(config),
                "Resolved factors (factors.json)": mo.json(factors_profile or {}),
            }),
        ]
        return mo.vstack(blocks)

    tab1_content = _overview()
    return (tab1_content,)


# ─── growth_analysis's per-split checks, read off its own table ──────────────
# The figures growth_analysis draws into `plots/` besides the headline rate are
# read here: each view is the stage's own statistic of its own
# table, held to the stage by `ExploreGrowthAnalysisFiguresShowTheRunnersStatisticTests`.
@app.cell(hide_code=True)
def _():
    def biomass_weighted_agreement(d, min_cells, band=0.01):
        """A copy of `_helpers.biomass_weighted_gaps` (a template cannot import
        FriendChip): one row per position x channel x split x reported rate
        where that rate and its biomass-weighted twin are both finite, with
        ``gap`` (weighted − reported), ``over_threshold`` (|gap| > ``band``,
        the stage's `BIOMASS_WEIGHTED_GAP_PER_HOUR`) and ``sparse`` (below
        ``min_cells`` cells per frame; a missing count is not sparse, and a
        threshold of 0 or none marks nothing). Every row is kept, the sparse
        ones marked, as the stage's agreement figure drew them."""
        import polars as pl

        schema = {"position": pl.String, "channel": pl.String,
                  "split_label": pl.String, "metric": pl.String,
                  "reported": pl.Float64, "biomass_weighted": pl.Float64,
                  "gap": pl.Float64, "over_threshold": pl.Boolean,
                  "sparse": pl.Boolean}
        pairs = (
            ("growth_rate", "growth_rate_biomass_weighted_positive_only"),
            ("growth_rate_all_windows", "growth_rate_biomass_weighted_all_windows"),
        )
        if d is None or d.is_empty():
            return pl.DataFrame(schema=schema)

        def num(col):
            return pl.col(col).cast(pl.Float64, strict=False).fill_nan(None)

        cells = (num("cells_per_frame_median") if "cells_per_frame_median" in d.columns
                 else pl.lit(None, dtype=pl.Float64))
        split = (pl.col("split_label").cast(pl.String) if "split_label" in d.columns
                 else pl.lit(None, dtype=pl.String))
        frames = [
            d.select(
                pl.col("position").cast(pl.String), pl.col("channel").cast(pl.String),
                split.alias("split_label"), pl.lit(metric).alias("metric"),
                num(metric).alias("reported"), num(weighted).alias("biomass_weighted"),
                cells.alias("_cells"),
            ).drop_nulls(["reported", "biomass_weighted"])
            for metric, weighted in pairs
            if metric in d.columns and weighted in d.columns
        ]
        if not frames:
            return pl.DataFrame(schema=schema)
        gate_on = min_cells is not None and float(min_cells) > 0
        sparse = (
            pl.col("_cells").is_not_null() & (pl.col("_cells") < float(min_cells))
            if gate_on else pl.lit(False)
        )
        return pl.concat(frames).with_columns(
            (pl.col("biomass_weighted") - pl.col("reported")).alias("gap"),
        ).with_columns(
            # A hair of tolerance, as the stage: a gap that IS the band is not over it.
            (pl.col("gap").abs() > band + 1e-12).alias("over_threshold"),
            sparse.fill_null(False).alias("sparse"),
        ).select(list(schema))

    def cell_number_agreement(d, min_cells):
        """``(points, medians)``, a copy of `growth_analysis.cell_number_gaps`:
        per position x channel x split where the cell-number rate is finite,
        ``biomass`` (the WHOLE-CHANNEL biomass-weighted rate, else recovered as
        the cell-number rate + the mean-size slope), ``cell_number``, ``gap``
        (= −d ln(mean cell area)/dt) and ``sparse`` (as
        `biomass_weighted_agreement`). ``medians``: per split and channel the
        median gap of the chambers that are not sparse, the line the stage drew
        per channel, since one chamber's slope over a short split is noisy."""
        import polars as pl

        schema = {"position": pl.String, "channel": pl.String,
                  "split_label": pl.String, "biomass": pl.Float64,
                  "cell_number": pl.Float64, "gap": pl.Float64,
                  "sparse": pl.Boolean}
        med_schema = {"split_label": pl.String, "channel": pl.String,
                      "median_gap": pl.Float64}
        rate, slope_col = "growth_rate_cell_number_all_windows", "mean_cell_area_log_slope"
        whole = "growth_rate_biomass_weighted_whole_channel"
        if d is None or d.is_empty() or not {rate, slope_col} <= set(d.columns):
            return pl.DataFrame(schema=schema), pl.DataFrame(schema=med_schema)

        def num(col):
            return pl.col(col).cast(pl.Float64, strict=False).fill_nan(None)

        cells = (num("cells_per_frame_median") if "cells_per_frame_median" in d.columns
                 else pl.lit(None, dtype=pl.Float64))
        split = (pl.col("split_label").cast(pl.String) if "split_label" in d.columns
                 else pl.lit(None, dtype=pl.String))
        biomass = num(whole) if whole in d.columns else num(rate) + num(slope_col)
        gate_on = min_cells is not None and float(min_cells) > 0
        sparse = (
            pl.col("_cells").is_not_null() & (pl.col("_cells") < float(min_cells))
            if gate_on else pl.lit(False)
        )
        points = d.select(
            pl.col("position").cast(pl.String), pl.col("channel").cast(pl.String),
            split.alias("split_label"), biomass.alias("biomass"),
            num(rate).alias("cell_number"), (-num(slope_col)).alias("gap"),
            cells.alias("_cells"),
        ).drop_nulls(["biomass", "cell_number"]).with_columns(
            sparse.fill_null(False).alias("sparse"),
        ).select(list(schema))
        medians = (
            points.filter(~pl.col("sparse"))
            .group_by(["split_label", "channel"], maintain_order=True)
            .agg(pl.col("gap").median().alias("median_gap"))
            .select(list(med_schema))
        )
        return points, medians

    def level_box_stats(d, keys, value):
        """The box the stage's per-level box plot draws (seaborn's, whose numbers
        are `matplotlib.cbook.boxplot_stats` at whis = 1.5), per ``keys``: the
        linear quartiles ``q1`` / ``median`` / ``q3``, each whisker the furthest
        value within 1.5 IQR of its quartile (the quartile itself when none is),
        and ``n``. A value past a whisker is an outlier, shown as its point."""
        import numpy as np
        import polars as pl

        rows = []
        for key, g in d.group_by(keys, maintain_order=True):
            x = g[value].cast(pl.Float64, strict=False).drop_nulls().drop_nans().to_numpy()
            if x.size == 0:
                continue
            q1, med, q3 = (float(v) for v in np.percentile(x, [25, 50, 75]))
            iqr = q3 - q1
            hi = x[x <= q3 + 1.5 * iqr]
            lo = x[x >= q1 - 1.5 * iqr]
            whisker_hi = q3 if hi.size == 0 or float(hi.max()) < q3 else float(hi.max())
            whisker_lo = q1 if lo.size == 0 or float(lo.min()) > q1 else float(lo.min())
            key = key if isinstance(key, tuple) else (key,)
            rows.append({**dict(zip(keys, key, strict=True)), "q1": q1, "median": med,
                         "q3": q3, "whisker_lo": whisker_lo, "whisker_hi": whisker_hi,
                         "n": int(x.size)})
        return pl.DataFrame(rows) if rows else pl.DataFrame()

    def sliding_window_bars(d):
        """``(bars, lines)``: one position's sliding-window histogram as
        growth_analysis drew it, from the stage's table
        (`sliding_window_distribution_*.csv`). ``bars``: one row per bin and
        sign holding a count (an empty bin left out), on the table's own bin
        edges, never re-binned; a rate of 0 counts as positive, as in the stage.
        ``lines``: per channel the rates' ``mean`` (the dashed line), ``min`` and
        ``max`` (the dotted ones), with ``n_rates``, the cell-frames counted."""
        import polars as pl

        bars = pl.concat([
            d.select(
                pl.col("channel").cast(pl.String),
                pl.col("bin_left").cast(pl.Float64).alias("x0"),
                pl.col("bin_right").cast(pl.Float64).alias("x1"),
                pl.col(column).cast(pl.Int64).alias("count"),
                pl.lit(sign).alias("sign"),
            )
            for column, sign in (("n_positive", "positive"), ("n_negative", "negative"))
        ]).filter(pl.col("count") > 0)
        per_channel = d.group_by("channel", maintain_order=True).agg(
            pl.col("n_rates").first(), pl.col("mean").first(),
            pl.col("min").first(), pl.col("max").first(),
        )
        lines = pl.concat([
            per_channel.select(
                pl.col("channel").cast(pl.String),
                pl.col(stat).cast(pl.Float64).alias("x"),
                pl.lit(stat).alias("line"),
                pl.col("n_rates").cast(pl.Int64),
            )
            for stat in ("mean", "min", "max")
        ])
        return bars, lines

    return (
        biomass_weighted_agreement,
        cell_number_agreement,
        level_box_stats,
        sliding_window_bars,
    )


# ─── Tab 2 — Growth Rate Distributions ───────────────────────────────────────
# Split like Tab 5: widgets → data prep (+ ridge widget creation) → assembly
# (reads ridge_widget.value), so no UIElement's .value is read in its own cell.
@app.cell(hide_code=True)
def _(
    AXIS_SHORT, DOSE_NA, DOSE_REFUSAL, DOSE_SHORT, as_cell_groups, cell_type_label,
    colour_preset, dunnett_identity, format_level, growth_df, mo, position_number,
):
    #: The cell groups the Dose-response tab draws (`as_cell_groups`): the
    #: channel on a usual plate, `<channel>-<cell type>` on a plate mixing
    #: orientations, so one ridgeline is one cell type.
    _available_channels = (
        sorted(
            str(c) for c in as_cell_groups(growth_df, dunnett_identity, position_number)
            ["channel"].drop_nulls().unique().to_list()
        )
        if "channel" in growth_df.columns else []
    )
    # Replaces click-a-ridge-to-filter: the ridgeline is now a plain Altair
    # facet (see the prep cell for why), and an explicit control says what it
    # does instead of relying on the reader discovering that ridges are clickable.
    _level_options = (
        sorted(
            growth_df["level"].drop_nulls().unique().to_list(),
            key=lambda v: (isinstance(v, str), v),
        )
        if "level" in growth_df.columns else []
    )
    ridge_level_sel = mo.ui.dropdown(
        options={"(all)": None,
                 **{f"{AXIS_SHORT}={format_level(v)}": v for v in _level_options}},
        value="(all)",
        label="Row table",
    )
    # Options name the cell type; `.value` is the group. Two groups one label
    # would name alike (a position the identity record leaves unnamed keeps
    # its bare channel) are told apart by the group, never collapsed.
    _ridge_opts = {}
    for _c in _available_channels:
        _label = cell_type_label(_c, colour_preset)
        _ridge_opts[_label if _label not in _ridge_opts else f"{_label} [{_c}]"] = _c
    ridge_channel_sel = mo.ui.radio(
        options=_ridge_opts,
        value=next(iter(_ridge_opts), None),
        label="Cell type",
    )
    # Normalises to the zero DOSE, as the Dose-response tab's toggle does: the
    # dose bound apart from the grouping axis where there is one.
    # Disabled where that tab's is: no zero to divide by on a categorical axis,
    # and nominating an arbitrary level as "the baseline" would be an invention.
    ridge_normalise_toggle = mo.ui.switch(
        label=f"Normalise to {DOSE_SHORT}=0" + DOSE_NA,
        value=False,
        disabled=DOSE_REFUSAL is not None,
    )
    ridge_gr_range = mo.ui.range_slider(
        start=-1.0, stop=5.0, value=[-0.5, 3.0],
        step=0.05, label="Growth rate display range",
    )
    #: Which view of the level figures: the ridgeline of one cell type, or
    #: growth_analysis's box per level over every cell type.
    dist_view_sel = mo.ui.radio(
        options={
            "Ridgeline per level (one cell type)": "ridge",
            "Box per level (one point per chamber)": "box",
            "One position's sliding windows": "window",
        },
        value="Ridgeline per level (one cell type)", label="View",
    )
    return (
        dist_view_sel,
        ridge_channel_sel,
        ridge_gr_range,
        ridge_level_sel,
        ridge_normalise_toggle,
    )


@app.cell(hide_code=True)
def _(
    AXIS_SHORT,
    DOSE_APART,
    DOSE_AXIS,
    DOSE_REFUSAL,
    DOSE_SHORT,
    LEVEL_GROUP_NAME,
    alt,
    as_cell_groups,
    cell_type_label,
    colour_preset,
    dose_frame,
    dose_view,
    dunnett_identity,
    figure,
    figure_name,
    growth_view,
    level_row,
    metric_select,
    mo,
    no_baseline_note,
    normalise_to_baseline,
    np,
    pl,
    position_number,
    ridge_channel_sel,
    ridge_font,
    ridge_gr_range,
    ridge_normalise_toggle,
):
    def _ridge_prep():
        if growth_view.is_empty() or not (
            {"growth_rate", "growth_rate_all_windows"} & set(growth_view.columns)
        ):
            _msg = mo.callout(mo.md("Growth data not available."), kind="warn")
            return None, _msg, None, None, None, None

        metric = metric_select.value or "growth_rate_all_windows"
        # The Dose-response tab's groups (`as_cell_groups`), the runners'
        # per-level group (channel, cell type): a plate mixing orientations
        # never pools two cell types into one ridgeline, nor divides them by
        # one dose-0 mean. A usual plate's group is its channel.
        _grouped = as_cell_groups(growth_view, dunnett_identity, position_number)
        ch_data = (
            _grouped.filter(pl.col("channel") == ridge_channel_sel.value)
            if ridge_channel_sel.value else _grouped
        )
        cm_col = "level"

        baseline_note = ""
        if (
            ridge_normalise_toggle.value and DOSE_REFUSAL is None
            and cm_col in ch_data.columns
        ):
            # Each cell group by its own zero-DOSE mean, through the one door
            # the Dose-response toggle uses: with a dose bound apart from the
            # grouping axis, the rows go on that dose first (`dose_frame`), so
            # each (group, grouping level) divides by its own dose-0 mean, as
            # `growth_model` normalises its per-level fits, never by grouping
            # level 0. The ridges stay one per grouping level. A
            # group without a positive baseline leaves the whole ridgeline
            # unnormalised, and says so.
            _rows = ch_data.with_row_index("_ridge_row")
            _on_dose = dose_frame(_rows, dose_view) if DOSE_APART else _rows
            _normalised, _, _left_out = normalise_to_baseline(
                _on_dose, metric, DOSE_AXIS
            )
            _groups = {
                k: (b, lv) for k, b, lv in _on_dose.select(
                    "channel", "base_channel", "group_level"
                ).unique().iter_rows()
            } if "base_channel" in _on_dose.columns else {}

            def _group_name(key):
                base, lv = _groups.get(key, (key, None))
                label = cell_type_label(base, colour_preset)
                if lv is None:
                    return label
                return LEVEL_GROUP_NAME.format(
                    base=label, factor=dose_view["within"], level=lv
                )

            baseline_note = no_baseline_note(
                _left_out, DOSE_SHORT, name=_group_name,
                consequence=", so this ridgeline is drawn unnormalised",
            )
            if not baseline_note and "_normalised" in _normalised.columns:
                ch_data = (
                    _rows.join(
                        _normalised.select("_ridge_row", "_normalised"),
                        on="_ridge_row", how="inner",
                    )
                    .with_columns(pl.col("_normalised").alias(metric))
                    .drop("_ridge_row", "_normalised")
                )

        cm_present = cm_col in ch_data.columns and ch_data[cm_col].is_not_null().any()
        cm_groups = (
            sorted(
                ch_data[cm_col].drop_nulls().unique().to_list(),
                key=lambda v: (isinstance(v, str), v),
            )
            if cm_present else []
        )

        lo, hi = ridge_gr_range.value
        filtered = ch_data.drop_nulls(subset=[metric]).filter(
            (pl.col(metric) >= lo) & (pl.col(metric) <= hi)
        )

        ridge_widget = None
        if cm_present and cm_groups:
            # One density curve per level over a shared bin grid (the gr_range window),
            # as row-faceted small multiples. Altair, not `wigglystuff.RidgelineChart`:
            # that widget hardcodes its x scale to the column INDEX and clips the y
            # labels at a fixed margin, neither reachable from Python.
            bin_edges = np.linspace(lo, hi, 61)
            centers = ((bin_edges[:-1] + bin_edges[1:]) / 2)
            rows = []
            for cm in cm_groups:
                vals = (
                    filtered.filter(pl.col(cm_col) == cm)[metric]
                    .drop_nulls().to_numpy().astype(float)
                )
                # density=True on empty input divides by zero → all-NaN; use zeros.
                dens = (
                    np.histogram(vals, bins=bin_edges, density=True)[0]
                    if vals.size else np.zeros(len(centers))
                )
                for x, d in zip(centers, dens):
                    rows.append({
                        cm_col: cm, "x": float(x), "density": float(d),
                    })
            dens_df = pl.DataFrame(rows)
            chart = (
                alt.Chart(dens_df)
                .mark_area(interpolate="monotone", opacity=0.85, line=True)
                .encode(
                    x=alt.X("x:Q", title=metric),
                    y=alt.Y("density:Q", title=None, axis=None),
                    row=level_row(),
                )
                .properties(width=560, height=54)
            )
            ridge_section: object = figure(
                chart,
                figure_name("ridgeline", metric, ridge_channel_sel.value,
                            scoped=True),
                ridge_font,
            )
        else:
            ridge_section = mo.callout(
                mo.md(f"No {AXIS_SHORT} levels available for the ridgeline plot."),
                kind="warn",
            )
        if dose_view["apart"] and DOSE_REFUSAL:
            # The switch says "see the note above the chart": this is the note,
            # in the Dose-response tab's words.
            ridge_section = mo.vstack([
                mo.callout(mo.md(
                    f"**No normalising to a dose:** {DOSE_REFUSAL.rstrip('.')}."
                ), kind="warn"),
                ridge_section,
            ])
        if baseline_note:
            ridge_section = mo.vstack([
                mo.callout(mo.md(baseline_note), kind="warn"), ridge_section,
            ])

        return ridge_widget, ridge_section, filtered, metric, cm_col, cm_groups

    (
        ridge_widget,
        ridge_section,
        ridge_filtered,
        ridge_metric,
        ridge_cm_col,
        ridge_cm_groups,
    ) = _ridge_prep()
    return ridge_cm_col, ridge_filtered, ridge_metric, ridge_section


@app.cell(hide_code=True)
def _(
    AXIS_SHORT,
    CHANNEL_COLORS,
    alt,
    as_cell_groups,
    box_font,
    cell_group_hexes,
    cell_type_label,
    channel_hex,
    channel_multiselect,
    colour_preset,
    dunnett_identity,
    figure,
    figure_name,
    growth_view,
    level_box_stats,
    level_x,
    metric_select,
    mo,
    pl,
    position_number,
):
    def _box_view():
        """growth_analysis's box per level (`growth_rates_bw_<metric>`): per cell
        type, the box over the chambers of each level with the stage's statistic
        (`level_box_stats`), each chamber a point. Over the gated rows
        (`growth_view`): the stage's box leaves the chambers its replicate gate
        leaves, and so does this."""
        metric = metric_select.value or "growth_rate_all_windows"
        if growth_view.is_empty() or metric not in growth_view.columns:
            return mo.callout(mo.md("Growth data not available."), kind="warn")
        d = growth_view
        if channel_multiselect.value:
            d = d.filter(pl.col("channel").is_in(list(channel_multiselect.value)))
        if "level" not in d.columns or d.is_empty() or d["level"].is_null().all():
            return mo.callout(mo.md(
                f"No {AXIS_SHORT} levels: the box per level groups the chambers by "
                "the factor bound to `analysis.factors.group_by` (`factors.csv`)."
            ), kind="warn")
        # Partly covered levels are a data error, as in the stage
        # (`_levels_covered_or_none`): refused with the positions named, never a
        # box over whichever chambers happen to have a level.
        missing = d.filter(pl.col("level").is_null())
        if not missing.is_empty():
            names = ", ".join(sorted({str(p) for p in missing["position"].to_list()}))
            return mo.callout(mo.md(
                f"The factor table covers {d.height - missing.height} of {d.height} "
                f"rows: no {AXIS_SHORT} for position(s) {names}. The box per level "
                "is not drawn, as growth_analysis refuses it, rather than drawn "
                "over the chambers that have one."
            ), kind="danger")
        # The runners' per-level group (`as_cell_groups`, as the Dose-response
        # tab): the channel, or on a plate mixing orientations each cell type
        # it carries, never two of them in one box. After the Cell
        # types filter, which picks channels.
        d = as_cell_groups(d, dunnett_identity, position_number)
        # Where a group's cell type is looked for: the growth table's channels
        # and the preset table's (the identity door's).
        page_channels = sorted(
            {str(c) for c in growth_view["channel"].drop_nulls().unique().to_list()}
            | ({str(c) for c in CHANNEL_COLORS.get(colour_preset, {})}
               if isinstance(colour_preset, str) else set())
        )
        d = d.select(
            pl.col("position").cast(pl.String), pl.col("channel").cast(pl.String),
            pl.col("level"),
            pl.col(metric).cast(pl.Float64, strict=False).fill_nan(None).alias("value"),
        ).drop_nulls("value")
        if d.is_empty():
            return mo.callout(mo.md(f"No `{metric}` values in this split."), kind="warn")
        stats = level_box_stats(d, ["channel", "level"], "value")
        y_title = f"{metric} (h⁻¹)"
        charts = []
        for ch in sorted(d["channel"].unique().to_list()):
            (colour,) = cell_group_hexes(
                [ch], colour_preset, channel_hex, cell_type_label, page_channels)
            st = stats.filter(pl.col("channel") == ch)
            pts = d.filter(pl.col("channel") == ch)
            charts.append(alt.layer(
                alt.Chart(st).mark_rule(color=colour, strokeWidth=1.5).encode(
                    x=level_x(), y=alt.Y("whisker_lo:Q", title=y_title),
                    y2="whisker_hi:Q"),
                alt.Chart(st).mark_bar(size=24, color=colour, opacity=0.45,
                                       stroke=colour).encode(
                    x=level_x(), y="q1:Q", y2="q3:Q",
                    tooltip=["level", alt.Tooltip("median:Q", format=".4f"),
                             alt.Tooltip("q1:Q", format=".4f"),
                             alt.Tooltip("q3:Q", format=".4f"), "n:Q"]),
                alt.Chart(st).mark_tick(size=24, thickness=2.5, color="black",
                                        orient="horizontal").encode(
                    x=level_x(), y="median:Q"),
                alt.Chart(pts).mark_point(filled=True, size=40, color=colour,
                                          opacity=0.9).encode(
                    x=level_x(), y="value:Q",
                    tooltip=["position", "level", alt.Tooltip("value:Q", format=".4f")]),
                alt.Chart(pl.DataFrame({"y": [0.0]})).mark_rule(
                    color="grey", strokeDash=[4, 3]).encode(y="y:Q"),
            ).properties(title=cell_type_label(ch, colour_preset), width=320, height=320))
        chart = alt.hconcat(*charts).resolve_scale(y="shared").properties(
            title=f"Growth rate per {AXIS_SHORT}: box over the chambers, each one a point")
        return mo.vstack([
            figure(chart, figure_name("growth_rates_box", metric, scoped=True),
                   box_font),
            mo.md(
                "_Box: the quartiles and median of the chambers' rates (one per "
                "position, from the growth table); whiskers: the furthest chamber "
                "within 1.5 × the interquartile range; a point past a whisker is "
                "an outlier. As growth_analysis's box plot, over the chambers "
                "the replicate gate keeps._"
            ),
        ])

    box_section = _box_view()
    return (box_section,)


@app.cell(hide_code=True)
def _(
    analysis_subdir, experiment_path, for_split, mo, pl, position_name, read_tables,
    split_note,
):
    #: growth_analysis's per-position histogram data: the
    #: figure's own bins and counts, one table per split under the whole
    #: chamber's `plots/`. The view has its own position picker.
    _hist_all = (
        read_tables(
            analysis_subdir(experiment_path, "plots"),
            "sliding_window_distribution.csv",
        )
        if experiment_path is not None else pl.DataFrame()
    )
    window_hist_df = for_split(_hist_all)
    window_hist_split_note = split_note(_hist_all, what="sliding-window histogram table")
    _positions = (
        sorted({int(p) for p in window_hist_df["position"].to_list()})
        if "position" in window_hist_df.columns and not window_hist_df.is_empty()
        else []
    )
    window_pos_sel = mo.ui.dropdown(
        options={position_name(p): p for p in _positions},
        value=position_name(_positions[0]) if _positions else None,
        label="Position",
    )
    return window_hist_df, window_hist_split_note, window_pos_sel


@app.cell(hide_code=True)
def _(
    CHANNEL_COLORS,
    alt,
    as_cell_groups,
    cell_group_hexes,
    cell_type_label,
    channel_hex,
    colour_preset,
    dunnett_identity,
    figure,
    figure_name,
    growth_df,
    mo,
    pl,
    position_name,
    position_number,
    sliding_window_bars,
    window_font,
    window_hist_df,
    window_hist_split_note,
    window_pos_sel,
):
    def _window_view():
        """growth_analysis's `PosNN_sliding_window_distribution_*` figure: every
        cell-frame's sliding-window rate of one position, a panel per channel,
        drawn from the stage's table (never from a lineage table)."""
        if window_hist_df.is_empty():
            return window_hist_split_note or mo.callout(mo.md(
                "No sliding-window histogram table for this split "
                "(the whole chamber's `plots/[<split>/]sliding_window_distribution"
                "_*.csv`, written by `growth_analysis`): re-run `growth_analysis`."
            ), kind="info")
        if window_pos_sel.value is None:
            return mo.md("_Pick a position._")
        pos = int(window_pos_sel.value)
        # One position, so a channel is one cell type; grouped so that its panel
        # takes that cell type's name and colour where another chamber of the
        # plate carries the other on the same channel.
        bars, lines = sliding_window_bars(as_cell_groups(
            window_hist_df.filter(pl.col("position").cast(pl.Int64) == pos),
            dunnett_identity, position_number))
        page_channels = sorted(
            ({str(c) for c in growth_df["channel"].drop_nulls().unique().to_list()}
             if "channel" in growth_df.columns else set())
            | ({str(c) for c in CHANNEL_COLORS.get(colour_preset, {})}
               if isinstance(colour_preset, str) else set())
        )
        panels = []
        for ch in sorted(lines["channel"].unique().to_list()):
            (colour,) = cell_group_hexes(
                [ch], colour_preset, channel_hex, cell_type_label, page_channels)
            b = bars.filter(pl.col("channel") == ch)
            ln = lines.filter(pl.col("channel") == ch)
            n = int(ln["n_rates"][0])
            panels.append(alt.layer(
                alt.Chart(b).mark_bar(opacity=0.55, strokeWidth=0.6, stroke="black")
                .encode(
                    x=alt.X("x0:Q", title="Growth rate (h⁻¹)"), x2="x1:Q",
                    y=alt.Y("count:Q", title="Count"), y2=alt.datum(0),
                    color=alt.Color(
                        "sign:N", title="Rate",
                        scale=alt.Scale(domain=["positive", "negative"],
                                        range=[colour, "#8c8c8c"]),
                    ),
                    tooltip=[alt.Tooltip("x0:Q", format=".4f", title="from"),
                             alt.Tooltip("x1:Q", format=".4f", title="to"),
                             "sign:N", "count:Q"],
                ),
                alt.Chart(ln.filter(pl.col("line") == "mean")).mark_rule(
                    color="black", strokeDash=[6, 3]).encode(
                    x="x:Q", tooltip=["line:N", alt.Tooltip("x:Q", format=".4f")]),
                alt.Chart(ln.filter(pl.col("line") != "mean")).mark_rule(
                    color="black", strokeDash=[2, 2]).encode(
                    x="x:Q", tooltip=["line:N", alt.Tooltip("x:Q", format=".4f")]),
            ).properties(
                title=f"{position_name(pos)} — {cell_type_label(ch, colour_preset)} "
                      f"(n = {n:,} cell-frames)",
                width=600, height=170,
            ))
        # Each panel's positive bars in its own cell type's colour.
        chart = alt.vconcat(*panels).resolve_scale(
            x="shared", color="independent").properties(
            title=f"{position_name(pos)} sliding-window growth rate distribution")
        return mo.vstack([
            figure(chart, figure_name(f"{position_name(pos)}_sliding_window_distribution"),
                   window_font),
            mo.md(
                "_Every cell-frame's sliding-window rate, the cell-frames a growth "
                "movie colours, on growth_analysis's own bins: a rate of 0 or more "
                "in the cell type's colour, a negative one grey. Dashed: the mean; "
                "dotted: the lowest and highest rate._"
            ),
        ])

    window_section = _window_view()
    return (window_section,)


@app.cell(hide_code=True)
def _(
    box_section,
    dist_view_sel,
    mo,
    pl,
    ridge_channel_sel,
    ridge_cm_col,
    ridge_filtered,
    ridge_gr_range,
    ridge_level_sel,
    ridge_metric,
    ridge_normalise_toggle,
    ridge_section,
    window_pos_sel,
    window_section,
):
    def _ridge_tab_assemble():
        if dist_view_sel.value == "box":
            return mo.vstack([dist_view_sel, box_section])
        if dist_view_sel.value == "window":
            return mo.vstack([dist_view_sel, window_pos_sel, window_section])
        if ridge_filtered is None:
            return mo.vstack([dist_view_sel, ridge_section])

        controls = mo.hstack(
            [ridge_channel_sel, ridge_normalise_toggle,
             ridge_gr_range, ridge_level_sel],
            align="start",
        )

        table_data = ridge_filtered
        _level = ridge_level_sel.value
        if _level is not None and ridge_cm_col in table_data.columns:
            table_data = table_data.filter(pl.col(ridge_cm_col) == _level)

        # One row per position x channel x split, since the growth table has no
        # track id.
        row_cols = [
            c for c in ("position", "channel", ridge_metric, ridge_cm_col)
            if c in table_data.columns
        ]
        row_table: object = (
            mo.ui.table(
                table_data.select(row_cols).sort(ridge_metric, descending=True),
                selection="multi",
            )
            if not table_data.is_empty()
            else mo.md("*No rows match the current filters.*")
        )

        return mo.vstack([
            dist_view_sel,
            controls,
            ridge_section,
            mo.md("### Growth-table rows (one per position × channel × split)"),
            row_table,
        ])

    tab2_content = _ridge_tab_assemble()
    return (tab2_content,)


# ─── Tab — Growth over time ────────────────────────────────────────
@app.cell(hide_code=True)
def _(Path, json, pl, position_name, position_number):
    #: A copy of the warehouse's `growth_time` ingest (a template
    #: cannot import FriendChip): `growth_time_analysis`'s per-position mean
    #: growth rate per frame, `<scope>/time_analysis/[<split>/]all_positions_
    #: <group>_<metric>_<scope>[_<split>].csv`. The group (the channel, or
    #: `<channel>-<cell type>` on a plate mixing orientations) and the metric
    #: are read off the filename, the metric token stripped from the END.
    _TIME_METRICS = {
        "all_windows": "growth_rate_all_windows",
        "positive_only": "growth_rate",
        "cell_number": "growth_rate_cell_number_all_windows",
    }

    def frame_hours(frames, frame_minutes, nominal_min):
        """A copy of `io.frame_times.frame_hours`: ``(hours, source)``, the
        recorded acquisition time when the record times EVERY frame, else
        ``frame x nominal_min`` — all or nothing, so one trace never mixes the
        two."""
        frames = [int(f) for f in frames]
        if frame_minutes and frames and all(f in frame_minutes for f in frames):
            return [float(frame_minutes[f]) / 60.0 for f in frames], "acquisition"
        return [f * float(nominal_min) / 60.0 for f in frames], "constant"

    def _tiff_root_of(experiment_path, config):
        """A copy of `_helpers._tiff_root`: `paths.tiff_directory`,
        relative to the experiment or absolute."""
        _paths = config.get("paths")
        _raw = (_paths.get("tiff_directory") if isinstance(_paths, dict) else None) \
            or "Tiff"  # tiff-root-exempt: a template copy of the door
        _p = Path(str(_raw)).expanduser()
        return _p if _p.is_absolute() else experiment_path / _p

    def _frame_minutes(tiff_root):
        """A copy of `io.frame_times.load_frame_minutes`: ``{position: {frame:
        minutes}}`` from the TIFF root's ``_frame_times.json`` (schema 1); ``{}``
        when absent, unreadable or another schema."""
        p = tiff_root / "_frame_times.json"
        try:
            rec = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
        except (OSError, ValueError):
            rec = None
        if not isinstance(rec, dict) or rec.get("schema") != 1:
            return {}
        out = {}
        for name, entry in (rec.get("positions") or {}).items():
            pos = position_number(name)
            if pos is None:
                continue
            try:
                fr = [int(f) for f in entry["frames"]]
                mins = [float(m) for m in entry["minutes"]]
            except (KeyError, TypeError, ValueError):
                continue
            if len(fr) == len(mins):
                out[pos] = dict(zip(fr, mins, strict=True))
        return out

    def _clock_key(table, pos):
        """Where position ``pos`` reads its clock in ``table``: its own entry,
        else its image's. The record times the acquired positions, and a
        chamber keeps its image's clock (`chamber_aliases`); its name
        (`Pos04-02`) leads with the image's (`Pos04`)."""
        n = int(pos)
        return n if n in table else position_number(position_name(n).partition("-")[0])

    def _session_offsets(tiff_root):
        """A copy of `io.frame_times.session_offset_minutes`: ``{position:
        minutes}`` from the imaging SESSION's first frame (the earliest
        ``start`` the record holds, the unanalysed acquisition of a LAS X
        restart included) to each position's first frame."""
        import datetime as _dt

        p = tiff_root / "_frame_times.json"
        try:
            rec = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
        except (OSError, ValueError):
            rec = None
        starts = {}
        for name, entry in ((rec or {}).get("positions") or {}).items() \
                if isinstance(rec, dict) and rec.get("schema") == 1 else ():
            if position_number(name) is None:
                continue
            try:
                starts[position_number(name)] = \
                    _dt.datetime.fromisoformat(str(entry["start"]))
            except (KeyError, TypeError, ValueError):
                continue
        if not starts:
            return {}
        t0 = min(starts.values())
        return {k: (v - t0).total_seconds() / 60.0 for k, v in starts.items()}

    def time_course_files(experiment_path, scope, config):
        """``(files, stale)``: the ``(split folder, path)`` of every
        ``all_positions_*.csv`` under ``<scope>/time_analysis/`` the runners'
        split door would read, and the folders it leaves out.

        A copy of `_helpers.growth_time_files`: a folder is judged
        by its split token (`io.splits.sanitize_split_label`, the folder every
        analysis writes) against the names `_resolve_split_ranges` reads (an
        entry with a two-number range) and ``growth_time_analysis.
        selected_splits``. While ``splits.split_ranges`` declares splits, the
        flat files (the unsplit run from before splits were added, named
        ``(unsplit)``), even when the selection names the root, and
        a folder no declared or selected split has, are an earlier run's, never
        drawn as a split. With nothing declared, every folder is read.
        """
        import re as _folder_re

        #: `io.splits.ROOT_SPLIT_LABEL` and `ROOT_SPLIT_TOKEN`: a selection
        #: naming the unsplit run.
        _root_names = ("Root (no splits)", "__root__")

        def _token(v):
            # `sanitize_split_label`: lower-case, runs of anything but letters,
            # digits and signs become one "-", none at the ends; None when
            # nothing names a folder.
            text = str(v).strip().lower() if v else ""
            if not text or not _folder_re.search(r"[a-z0-9]", text):
                return None
            parts = _folder_re.split(r"[^a-z0-9+-]+", text)
            while parts and not parts[0]:
                parts.pop(0)
            while parts and not parts[-1]:
                parts.pop()
            return "-".join(parts) or None

        base = experiment_path / "Growth_rates_analysis" / scope / "time_analysis"
        if not base.is_dir():
            return [], []
        cfg = config if isinstance(config, dict) else {}
        _splits = cfg.get("splits")
        _ranges = _splits.get("split_ranges") if isinstance(_splits, dict) else None
        declared = set()
        for e in _ranges if isinstance(_ranges, list) else ():
            rng = e.get("range") if isinstance(e, dict) else None
            if not (isinstance(rng, list) and len(rng) == 2):
                continue
            try:
                int(rng[0]), int(rng[1])
            except (TypeError, ValueError):
                continue
            _tok = _token(str(e.get("name", "split")))
            if _tok:
                declared.add(_tok)
        _section = cfg.get("growth_time_analysis")
        _sel = _section.get("selected_splits") if isinstance(_section, dict) else None
        # `io.names.name_list`, as `normalize_selected_splits` reads a list.
        selection = [
            t for t in (str(v).strip() for v in _sel if v is not None) if t
        ] if isinstance(_sel, (list, tuple)) else []
        kept = declared | {
            t for t in (_token(v) for v in selection if v not in _root_names) if t
        }
        files, stale = [], []
        root_files = sorted(base.glob("all_positions_*.csv"))
        if declared and root_files:
            stale.append("(unsplit)")
        elif root_files:
            files += [("", f) for f in root_files]
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            found = sorted(d.glob("all_positions_*.csv"))
            if not found:
                continue
            if declared and _token(d.name) not in kept:
                stale.append(d.name)
            else:
                files += [(d.name, f) for f in found]
        return files, stale

    def nominal_interval(config):
        """``(minutes, problem)``: a copy of `_helpers.frame_interval_min`, the
        configured frame interval (the config default, 5, when unset). One that
        is no number of minutes above zero gives ``(nan, problem)``, the words
        every stage refuses it with, and nothing is drawn on it.
        """
        import math

        _cfg = config if isinstance(config, dict) else {}
        _section = _cfg.get("growth_analysis")
        raw = (_section if isinstance(_section, dict) else {}).get(
            "time_between_images_min")
        if raw is None:
            return 5.0, ""
        try:
            value = float("nan") if isinstance(raw, bool) else float(raw)
        except (TypeError, ValueError, OverflowError):
            value = float("nan")
        if math.isfinite(value) and value > 0:
            return value, ""
        return float("nan"), (
            "growth_analysis.time_between_images_min must be a number of minutes "
            f"> 0, got {raw!r}")

    def frame_clock(experiment_path, config, sources):
        """``frame -> hours`` on the clock `load_growth_time` gave the curves,
        for ANY frame: a switch falls where no growth window was measured, so
        the time course itself has no row to read it from.

        ``sources`` is ``{position: time_source}`` of the curves drawn, so each
        position keeps the clock it was drawn on. A frame's hours are the
        median over those positions, as `data_quality` times its own; ``None``
        when none of them times it, as where the configured interval is the only
        clock and is none (`nominal_interval`).
        """
        import statistics

        nominal, problem = nominal_interval(config)
        tiff_root = _tiff_root_of(experiment_path, config)
        minutes, offsets = _frame_minutes(tiff_root), _session_offsets(tiff_root)

        def hours_of(frame):
            found = []
            for pos, source in sources.items():
                if source != "acquisition":
                    if not problem:
                        found.append(frame * nominal / 60.0)
                    continue
                at = (minutes.get(_clock_key(minutes, pos)) or {}).get(frame)
                if at is not None:
                    found.append(
                        (at + offsets.get(_clock_key(offsets, pos), 0.0)) / 60.0)
            return statistics.median(found) if found else None

        return hours_of

    def load_growth_time(experiment_path, scope, config, channels,
                         earlier_unsplit=False):
        """Every split's time course for one scope, one row per (position,
        frame, cell group, metric), with ``hours`` on the acquisition's own
        clock and ``time_source`` saying which clock it is.

        With ``earlier_unsplit``, only the flat files `time_course_files` left
        out as an unsplit run's from before splits were declared, read apart
        (split "") so they never move the splits' clock: the tab shows them
        under ``(unsplit)``, as `for_split` shows every other table's flat
        copy, and never stitches them with the splits. Empty when
        none was left out (nothing declared).
        """
        if experiment_path is None:
            return pl.DataFrame()
        files, _stale = time_course_files(experiment_path, scope, config)
        if earlier_unsplit:
            _base = experiment_path / "Growth_rates_analysis" / scope / "time_analysis"
            files = (
                [("", f) for f in sorted(_base.glob("all_positions_*.csv"))]
                if "(unsplit)" in _stale else []
            )
        if not files:
            return pl.DataFrame()
        known = sorted({str(c) for c in channels}, key=len, reverse=True)
        frames = []
        for split, f in files:
            stem = f.stem.removesuffix(f"_{split}") if split else f.stem
            stem = stem.removesuffix(f"_{scope}").removeprefix("all_positions_")
            token = next((t for t in _TIME_METRICS if stem.endswith(f"_{t}")), None)
            if token is None:
                continue
            group = stem.removesuffix(f"_{token}")
            channel = next(
                (c for c in known if group == c or group.startswith(f"{c}-")),
                group.split("-", 1)[0],
            )
            try:
                df = pl.read_csv(f, infer_schema_length=None)
            except Exception:  # noqa: BLE001 - besteffort: an unreadable file is skipped
                continue
            if not {"frame", "mean_growth_rate", "position"} <= set(df.columns):
                continue
            # The frame's window SD, the windows counted and (cell number only)
            # the biomass rate, as the runner wrote them; null when a table
            # from before them lacks one.
            _extra = [
                (pl.col(src).cast(pl.Float64, strict=False) if src in df.columns
                 else pl.lit(None, dtype=pl.Float64)).alias(name)
                for src, name in (("std_growth_rate", "sd_frame"),
                                  ("count", "count"),
                                  ("biomass_rate", "biomass_rate"))
            ]
            frames.append(df.select(
                pl.col("position").cast(pl.Int64, strict=False).alias("_pos"),
                pl.col("frame").cast(pl.Int64, strict=False),
                pl.col("mean_growth_rate").cast(pl.Float64, strict=False)
                .alias("value"),
                *_extra,
            ).with_columns(
                pl.lit(split).alias("split"), pl.lit(group).alias("cell_group"),
                pl.lit(channel).alias("channel"),
                pl.lit(_TIME_METRICS[token]).alias("metric"),
            ))
        if not frames:
            return pl.DataFrame()
        out = pl.concat(frames, how="diagonal_relaxed").drop_nulls(
            ["_pos", "frame", "value"])
        # The clock, per POSITION across every split: the record's minutes when
        # it times every frame the position has, else frame x the configured
        # interval; no hours where that is the only clock and it is none, as
        # `growth_time_clock`.
        nominal, problem = nominal_interval(config)
        tiff_root = _tiff_root_of(experiment_path, config)
        minutes = _frame_minutes(tiff_root)
        # Since the imaging SESSION began: a second acquisition in one file (a
        # LAS X restart) sits where it was imaged, not at 0 h.
        offsets = _session_offsets(tiff_root)
        clock = []
        for pos in sorted(out["_pos"].unique().to_list()):
            fr = sorted(out.filter(pl.col("_pos") == pos)["frame"].unique().to_list())
            hours, src = frame_hours(fr, minutes.get(_clock_key(minutes, pos)), nominal)
            if src == "acquisition":
                hours = [h + offsets.get(_clock_key(offsets, pos), 0.0) / 60.0
                         for h in hours]
            elif problem:
                hours, src = [None] * len(fr), None
            clock.extend(
                {"_pos": pos, "frame": f, "hours": h, "time_source": src}
                for f, h in zip(fr, hours, strict=True)
            )
        out = out.join(
            pl.DataFrame(clock, schema={"_pos": pl.Int64, "frame": pl.Int64,
                                        "hours": pl.Float64, "time_source": pl.String}),
            on=["_pos", "frame"], how="left",
        )
        return out.with_columns(
            pl.col("_pos").cast(pl.String).alias("position")
        ).drop("_pos")

    def time_course_bands(d, keys):
        """``(by_pos, agg)``: the curve over positions the runner drew
        (`growth_time_analysis`'s pooled and per-level curves), per
        bin ``x``. Each position's rows are averaged within a bin; per
        ``keys + [x]``, ``mean`` is the mean across positions, ``sd`` their SD
        (ddof 1) and ``lo``/``hi`` the band mean ± 1 SD ACROSS POSITIONS,
        null on a bin resting on one position (no band, as the runner). It is
        not a confidence interval: positions are media-coupled technical
        replicates. With a ``biomass_rate`` column, ``biomass`` is its mean
        across positions (the cell-number figure's dashed line)."""
        import polars as pl

        has_bm = "biomass_rate" in d.columns
        by_pos = d.group_by(keys + ["position", "x"]).agg(
            pl.col("value").mean().alias("value"),
            *([pl.col("biomass_rate").mean().alias("biomass_rate")] if has_bm else []),
        )
        two = pl.col("n_positions") >= 2
        agg = by_pos.group_by(keys + ["x"]).agg(
            pl.col("value").mean().alias("mean"),
            pl.col("value").std().alias("sd"),
            pl.len().alias("n_positions"),
            *([pl.col("biomass_rate").mean().alias("biomass")] if has_bm else []),
        ).with_columns(
            pl.when(two).then(pl.col("mean") - pl.col("sd")).alias("lo"),
            pl.when(two).then(pl.col("mean") + pl.col("sd")).alias("hi"),
        )
        return by_pos, agg

    def position_time_course(d, keys, *, band):
        """``(rows, n)``: one position's curve as the runner drew it, frame by
        frame: ``lo``/``hi`` = the frame mean ± the SD of that frame's windows
        (``sd_frame``, the table's ``std_growth_rate``), null where ``band`` is
        off (the cell-number rate, whose SD is undefined) or the table has none;
        ``n`` the windows counted (``count``) summed per ``keys``, the runner's
        legend n."""
        import polars as pl

        sd = (pl.col("sd_frame") if band and "sd_frame" in d.columns
              else pl.lit(None, dtype=pl.Float64))
        rows = d.with_columns(
            (pl.col("value") - sd).alias("lo"), (pl.col("value") + sd).alias("hi"))
        n = d.group_by(keys, maintain_order=True).agg(
            pl.col("count").sum().cast(pl.Int64).alias("n_windows")
        ) if "count" in d.columns else None
        return rows, n

    def cell_group_look(group, channel, preset, hex_of, label_of, channels):
        """``(colour, legend label)`` of one curve's cell group.

        The group is the runner's `experiment_cell_group`: the channel, whose
        look is the channel's own (``hex_of`` / ``label_of``: `channel_hex`,
        `cell_type_label`), or ``<channel>-<CellType>`` on a plate mixing
        orientations, which takes the colour of the channel the identity binds
        to that cell type (colour follows the cell type, not the fluorophore)
        and is named "<cell type> (<channel>)". The channels looked among are
        the identity table's own, else ``channels``, the ones the page knows
        (its preset table's and its tables'): a cell type is found through the
        identity door, never a fluorophore spelled here."""
        import re

        group, channel = str(group), str(channel)
        if group == channel or not group.startswith(channel + "-"):
            return hex_of(channel, preset), label_of(channel, preset)
        token = group[len(channel) + 1:]

        def _tok(text):
            # `cell_type_token`: each run of non-alphanumerics one "_".
            return re.sub(r"[^0-9A-Za-z]+", "_", str(text)).strip("_") or "unnamed"

        names = list(preset) if isinstance(preset, dict) else list(channels)
        for other in names:
            role = label_of(other, preset).split(" (", 1)[0]
            if _tok(role) == token:
                return hex_of(other, preset), f"{role} ({channel})"
        return hex_of(channel, preset), f"{token.replace('_', ' ')} ({channel})"

    def cell_group_colours(groups, frame, preset, hex_of, label_of, channels):
        """The colour of each of a chart's cell groups ``groups``, by
        `cell_group_look`: a mixed plate's ``<channel>-<CellType>`` group in its
        cell type's colour, never its fluorophore's. ``frame``
        names each group's fluorophore (its ``channel`` and ``fluor``
        columns); ``channels`` are the ones a cell type is looked for among."""
        fluor_of = {
            str(g): str(f)
            for g, f in frame.select(["channel", "fluor"]).unique().iter_rows()
        }
        return [
            cell_group_look(str(g), fluor_of.get(str(g), str(g)), preset, hex_of,
                            label_of, channels)[0]
            for g in groups
        ]

    def cell_group_fluor(group, channels):
        """The fluorophore of a cell group ``group`` from a table that names
        none beside it: the longest of ``channels`` the group is, or starts
        ``<channel>-`` (a mixed plate's ``<channel>-<CellType>``), so a channel
        spelt with a hyphen (``mScarlet-I``) stays itself; else the group."""
        group = str(group)
        known = sorted({str(c) for c in channels}, key=len, reverse=True)
        return next(
            (c for c in known if group == c or group.startswith(c + "-")), group
        )

    def cell_group_hexes(groups, preset, hex_of, label_of, channels):
        """The colour of each of a chart's cell groups ``groups`` from a table
        that names no fluorophore beside the group (the Statistics summary, the
        single-cell tables, the interaction model's fits), by `cell_group_look`
        on the group's `cell_group_fluor`."""
        return [
            cell_group_look(str(g), cell_group_fluor(g, channels), preset, hex_of,
                            label_of, channels)[0]
            for g in groups
        ]

    return (
        cell_group_colours, cell_group_fluor, cell_group_hexes, cell_group_look,
        frame_clock, load_growth_time, nominal_interval,
        position_time_course, time_course_bands, time_course_files,
    )


@app.cell(hide_code=True)
def _(position_number):
    #: data_quality's advisory timeline record, as recorded, placed on the
    #: Growth over time chart's axis. Nothing here judges a frame,
    #: and nothing here moves a split, a window or an axis.

    def switch_summary(block):
        """The line `friendchip status` prints for the verdict's
        ``medium_switch`` block (a copy of the stage's own `switch_summary`)."""
        if not block.get("evaluated"):
            return f"medium switch: not evaluated ({block.get('reason', 'no data')})"
        cands = block.get("candidates") or []
        found = ", ".join(
            f"{c['frame']} ({switch_words.get(c['kind'], c['kind'])})" for c in cands)
        declared = block.get("declared_switches") or []
        agree = block.get("agrees_with_declared")
        unchecked = block.get("declared_unchecked") or []
        tail = (
            "no switch declared" if not declared
            else f"declared {', '.join(str(f) for f in declared)}: "
            + ("cannot be checked" if agree is None
               else "agrees" if agree else "does NOT agree")
            + (f" ({', '.join(str(f) for f in unchecked)} not tracked after the switch)"
               if unchecked else "")
        )
        return f"medium switch: candidates at frame {found or 'none'}; {tail}"

    #: A candidate's recorded ``kind`` in the runner's words.
    switch_words = {"disturbance_and_growth_change": "disturbance + growth change",
                    "disturbance_only": "disturbance only",
                    "growth_change_only": "growth change only"}

    def _level_text(level):
        """A level as data_quality spells it in a panel's key, unprefixed."""
        try:
            # level-coercion-ok: spelling only; a text level keeps its own name
            return f"{float(level):g}"
        except (TypeError, ValueError):
            return str(level).strip() or "(unset)"

    def _panel_of(by_key, level):
        """The panel data_quality keyed by ``level`` (its `level_text`), or
        None: the bare level, or ``Cm <n>`` on the Cm axis and, in an older
        verdict, on every axis."""
        text = _level_text(level)
        return next((by_key[k] for k in (text, f"Cm {text}") if k in by_key), None)

    def timeline_marks(verdict, *, view, position, levels, groups, x_of, window):
        """``(rows, line)``: the marks data_quality's base ``verdict`` gives the
        chart, and the one line that says what they are or why there are none.

        ``view`` is the tab's curve (``level``, ``pooled``, ``position`` with
        its ``position``); ``levels`` its facets (``[None]`` unfaceted) and
        ``groups`` ``{cell group: name}`` its curves. ``x_of`` puts a recorded
        frame on the chart's axis (None: not timed); ``window`` is the ``(first,
        last)`` x the chart already draws, so a mark never widens the axis:
        one outside it is named in the line instead.

        A row is one mark in one facet: ``layer`` ``switch`` (every recorded
        candidate and every switch that was declared when data_quality ran,
        told apart by ``mark``) or ``steady`` (an interval recorded steady,
        ``x`` to ``x2``, for one ``cell_group``), with the frames as recorded in
        ``marked_frames``. Steady intervals are recorded per level, or per
        position of an ungrouped experiment, so only the view drawing that
        panel marks them.
        """
        def _whole(v):
            try:
                return int(v)
            except (TypeError, ValueError):
                return None

        def _entries(seq, *keys):
            """The records of ``seq`` that hold a frame under every key."""
            return [e for e in (seq if isinstance(seq, list) else [])
                    if isinstance(e, dict)
                    and all(_whole(e.get(k)) is not None for k in keys)]

        if not isinstance(verdict, dict):
            return [], ("no verdict to read (`whole_chamber/data_quality/"
                        "data_quality_verdict.json`): run `friendchip data_quality`.")
        rows, said, outside, untimed = [], [], [], []
        lo, hi = window
        switch, steady = verdict.get("medium_switch"), verdict.get("steady_state")
        missing = [name for name, block in (("medium switch", switch),
                                            ("steady state", steady))
                   if not isinstance(block, dict)]
        if missing:
            said.append(f"{' and '.join(missing)}: not in this verdict (an older "
                        "data_quality wrote it, or its run could not measure this); "
                        "re-run `friendchip data_quality`")

        if isinstance(switch, dict):
            cands = [{**c, "kind": str(c.get("kind"))}
                     for c in _entries(switch.get("candidates"), "frame")]
            declared = [f for f in map(_whole, switch.get("declared_switches") or [])
                        if f is not None]
            said.append(switch_summary(
                {**switch, "candidates": cands, "declared_switches": declared}))
            marks = [(f, "declared switch", "") for f in declared] + [
                (int(c["frame"]),
                 f"candidate: {switch_words.get(c['kind'], c['kind'])}",
                 f"growth change at frame {c['growth_change_frame']}"
                 if c.get("growth_change_frame") is not None else "")
                for c in cands
            ] if switch.get("evaluated") else []
            for frame, mark, detail in marks:
                x = x_of(frame)
                if x is None:
                    untimed.append(f"{mark} {frame}")
                elif not lo <= x <= hi:
                    outside.append(f"{mark} {frame}")
                else:
                    rows += [{"layer": "switch", "level": lv, "x": x, "mark": mark,
                              "marked_frames": str(frame), "mark_detail": detail}
                             for lv in levels]

        panels = steady.get("panels") if isinstance(steady, dict) else None
        panels = {
            str(g): by["growth"] for g, by in (
                panels.items() if isinstance(panels, dict) else ())
            if isinstance(by, dict) and isinstance(by.get("growth"), dict)
        }
        keys = {str(k) for by in panels.values() for k in by}
        # Pooled (ungrouped) panels are keyed ``PosNN``, or ``PosNN-kk``.
        per_position = bool(keys) and all(
            k.startswith("Pos") and position_number(k) is not None for k in keys)
        if not isinstance(steady, dict):
            pass
        elif not steady.get("evaluated"):
            said.append(
                f"steady state: not evaluated ({steady.get('reason', 'no data')})")
        elif not keys:
            said.append("steady state: no growth panel recorded")
        elif per_position != (view == "position") or (
                view == "pooled" or (view == "level" and levels == [None])):
            said.append(
                "steady state: recorded per position (the experiment was not "
                "grouped), so only the *One position* curve marks it" if per_position
                else "steady state: recorded per level, so only curves drawn per "
                "level mark it")
        else:
            n, n_out, n_untimed, none, absent = 0, 0, 0, [], []
            for group, name in groups.items():
                by_key = panels.get(str(group)) or {}
                for lv in levels:
                    where = name if lv is None else f"{name} at {_level_text(lv)}"
                    if per_position:
                        items = next((v for k, v in by_key.items()
                                      if position_number(k) == _whole(position)), None)
                    else:
                        items = _panel_of(by_key, lv)
                    if items is None:
                        absent.append(where)
                        continue
                    found = [i for i in _entries(items, "start_frame", "end_frame")
                             if i.get("kind") == "steady"]
                    if not found:
                        none.append(where)
                    for i in found:
                        first, last = int(i["start_frame"]), int(i["end_frame"])
                        x, x2 = x_of(first), x_of(last)
                        if x is None or x2 is None:
                            n_untimed += 1
                        elif x2 < lo or x > hi:
                            n_out += 1
                        else:
                            n += 1
                            rows.append({
                                "layer": "steady", "level": lv, "cell_group": group,
                                "x": max(x, lo), "x2": min(x2, hi),
                                "mark": "steady interval",
                                "marked_frames": f"{first}-{last}",
                                "mark_detail": str(i.get("label") or ""),
                            })
            said.append(
                f"steady state: {n} interval(s) marked, judged on the whole "
                "chamber's growth, not on this curve"
                + (f" ({steady['basis']})" if steady.get("basis") else "")
                + (f"; none steady: {', '.join(none)}" if none else "")
                + (f"; no panel recorded: {', '.join(absent)}" if absent else ""))
            if n_out:
                outside.append(f"{n_out} steady interval(s)")
            if n_untimed:
                untimed.append(f"{n_untimed} steady interval(s)")
        if outside:
            said.append("recorded outside the stretch drawn here: "
                        + ", ".join(outside))
        if untimed:
            said.append("not placed, no acquisition time: " + ", ".join(untimed))
        return rows, "; ".join(said) + "."

    return switch_summary, timeline_marks


@app.cell(hide_code=True)
def _(
    add_level_column, axis, config, experiment_path, factors_df, growth_df,
    growth_gated, load_growth_time, pl, scope_select, time_course_files,
):
    #: The time course with the position's level, through the same gate as the
    #: Growth tabs: a position x channel x split the gate took out of
    #: `growth_data.csv` (sparse, coupled to a sparse partner, or declared
    #: excluded; named in the sidebar) is marked `in_level_stats` = false, and
    #: the per-level view leaves it, as `growth_time_analysis`'s per-level
    #: curves did; its own curve and the all-positions curve keep it, as the
    #: runner's did. A row the growth table does not have is kept
    #: (unmeasured, not empty).
    _channels = (
        growth_df["channel"].drop_nulls().unique().to_list()
        if "channel" in growth_df.columns else []
    )
    _gt = load_growth_time(experiment_path, scope_select.value, config, _channels)
    # An unsplit run's flat files from before splits were declared, read apart
    # and marked: shown under `(unsplit)` through `for_split`, never stitched
    # with the splits.
    _gt_flat = load_growth_time(
        experiment_path, scope_select.value, config, _channels, earlier_unsplit=True)
    if not _gt_flat.is_empty():
        _gt = pl.concat([
            _gt.with_columns(pl.lit(False).alias("earlier_unsplit")),
            _gt_flat.with_columns(pl.lit(True).alias("earlier_unsplit")),
        ], how="diagonal_relaxed")
    # The folders of splits the config no longer declares, left out by
    # `time_course_files` and named on the panel; the flat files it
    # leaves out are read above, so they are not named.
    gtime_stale_splits = [
        s for s in (
            time_course_files(experiment_path, scope_select.value, config)[1]
            if experiment_path is not None else []
        ) if s != "(unsplit)"
    ]
    gtime_df = add_level_column(_gt, factors_df, axis) if not _gt.is_empty() else _gt

    def _keys(df):
        _s = next((c for c in ("split_label", "split") if c in df.columns), None)
        if df.is_empty() or _s is None or not {"position", "channel"} <= set(df.columns):
            return set()
        return {
            (str(p), str(c), str(s or ""))
            for p, c, s in df.select(["position", "channel", _s]).iter_rows()
        }

    _gone = _keys(growth_df) - _keys(growth_gated)
    gtime_gated_out = sorted(_gone)
    if not gtime_df.is_empty():
        _out = pl.DataFrame(
            list(_gone), schema={"position": pl.String, "channel": pl.String,
                                 "split": pl.String}, orient="row",
        ).with_columns(pl.lit(False).alias("in_level_stats"))
        gtime_df = gtime_df.join(
            _out, on=["position", "channel", "split"], how="left",
        ).with_columns(pl.col("in_level_stats").fill_null(True))
    return gtime_df, gtime_gated_out, gtime_stale_splits


@app.cell(hide_code=True)
def _(mo):
    #: The panel's own controls. The x axis is the acquisition's own clock, the
    #: clock restarted at each split, or the frame number; stitching puts every
    #: split on one axis, side by side, instead of the sidebar's split alone.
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
    #: Which of `growth_time_analysis`'s curves: the positions of
    #: each level pooled, every position pooled, or one position alone.
    gtime_view_select = mo.ui.radio(
        options={
            "Per level: mean ± SD across positions": "level",
            "All positions pooled (every level): mean ± SD across positions":
                "pooled",
            "One position: mean ± SD of the frame's windows": "position",
        },
        value="Per level: mean ± SD across positions", label="Curve",
    )
    return gtime_axis_select, gtime_stitch_toggle, gtime_view_select


@app.cell(hide_code=True)
def _(gtime_df, mo, position_name):
    #: The position the one-position view draws.
    _positions = (
        sorted({str(p) for p in gtime_df["position"].to_list()},
               key=lambda s: (not s.isdigit(), int(s) if s.isdigit() else 0, s))
        if "position" in gtime_df.columns and not gtime_df.is_empty() else []
    )
    gtime_position_select = mo.ui.dropdown(
        options={position_name(p) if p.isdigit() else p: p for p in _positions},
        value=(position_name(_positions[0]) if _positions and _positions[0].isdigit()
               else (_positions[0] if _positions else None)),
        label="Position",
    )
    return (gtime_position_select,)


@app.cell(hide_code=True)
def _(gtime_axis_select, mo):
    #: The bin, in the axis's own unit, so it is re-made when the axis changes.
    #: 1 h / 10 frames by default: a stitched axis spans the whole acquisition,
    #: and the chart's rows are inlined into the page.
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
def _(format_level, gtime_df, mo):
    #: The levels drawn — all by default.
    _levels = (
        sorted({format_level(v) for v in gtime_df["level"].to_list() if v is not None},
               key=lambda s: (not s.replace(".", "", 1).isdigit(), s))
        if "level" in gtime_df.columns and not gtime_df.is_empty() else []
    )
    gtime_level_select = mo.ui.multiselect(
        options=_levels, value=_levels, label="Levels",
    )
    return (gtime_level_select,)


@app.cell(hide_code=True)
def _():
    #: Two-sided 95% t quantiles by degrees of freedom; 1.96 past 30 (the
    #: study explorer's table: a CI over a few positions needs t). One table
    #: for every CI over chambers the notebook draws itself (Growth vs partner
    #: fraction, Depth); Growth over time shows the stage's SD instead.
    T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
            7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179,
            13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101,
            19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064,
            25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042}
    return (T975,)


@app.cell(hide_code=True)
def _(
    AXIS_SHORT,
    CHANNEL_COLORS,
    alt,
    cell_group_look,
    cell_type_label,
    channel_hex,
    channel_multiselect,
    colour_preset,
    config,
    data_quality_data,
    experiment_path,
    figure,
    for_split,
    format_level,
    frame_clock,
    gtime_axis_select,
    gtime_bin_select,
    gtime_df,
    gtime_font,
    gtime_gated_out,
    gtime_level_select,
    gtime_position_select,
    gtime_stale_splits,
    gtime_stitch_toggle,
    gtime_view_select,
    json,
    level_row,
    metric_select,
    mo,
    nominal_interval,
    pl,
    position_multiselect,
    position_name,
    position_time_course,
    scope_select,
    split_note,
    split_select,
    time_course_bands,
    timeline_marks,
):
    #: Rows the chart may inline. Every row is written into the page, escaped,
    #: at ~0.5 kB a row, and marimo replaces the whole tab set with a callout
    #: past 5 MB: 5000 rows keeps the panel under ~3 MB.
    _ROW_BUDGET = 5000
    #: The cell-number rate: its curves carry the whole channel's
    #: biomass rate dashed beside them, and one position's curve has no band.
    _CELL_NUMBER = "growth_rate_cell_number_all_windows"
    #: data_quality's marks: (mark, colour, dash, width). Two mid tones that
    #: read on a light and a dark page; the dash tells the kinds apart without
    #: the colour, and a declared switch is wide, so a candidate at the same
    #: frame is seen on top of it.
    _MARKS = (
        ("declared switch", "#a6a6a6", [9, 4], 6),
        ("candidate: disturbance + growth change", "#e8590c", [1, 0], 1.8),
        ("candidate: disturbance only", "#e8590c", [6, 3, 1, 3], 1.8),
        ("candidate: growth change only", "#e8590c", [2, 3], 1.8),
        ("steady interval (bar above, per cell type)", "#888888", [1, 0], 4),
    )

    def _timeline_verdict():
        """The experiment's BASE verdict, the one that holds data_quality's
        whole-movie record: the flat file `load_data_quality` read (its split is
        ""), never a split's, nor the folder a `--positions` run writes."""
        return next((v for s, v in (data_quality_data or {}).get("verdicts") or []
                     if s == ""), None)

    def _mark_layers(marks, x, colour, groups):
        """The layers of `timeline_marks`' ``marks``: a full-height line per
        switch, and per cell group a thin bar over the plot where its panel was
        recorded steady."""
        drawn = {m["mark"] for m in marks}
        kinds = [k for k in _MARKS if k[0].partition(" (")[0] in drawn]
        # A kind this page does not know keeps its own words.
        kinds += [(m, "#e8590c", [4, 2], 1.8) for m in sorted(
            drawn - {k[0].partition(" (")[0] for k in _MARKS})]
        names = [k[0] for k in kinds]
        _legend = alt.Legend(title="data_quality (advisory)", symbolType="stroke",
                             symbolSize=300, labelLimit=320)
        out = [
            alt.Chart().transform_filter(alt.datum.layer == "switch")
            .mark_rule()
            .encode(
                x=x,
                # Ordinal, or Vega-Lite spreads the widths between two ends.
                strokeWidth=alt.StrokeWidth("mark:N", legend=_legend, scale=alt.Scale(
                    type="ordinal", domain=names, range=[k[3] for k in kinds])),
                stroke=alt.Stroke("mark:N", legend=_legend, scale=alt.Scale(
                    domain=names, range=[k[1] for k in kinds])),
                strokeDash=alt.StrokeDash("mark:N", legend=_legend, scale=alt.Scale(
                    domain=names, range=[k[2] for k in kinds])),
                tooltip=[alt.Tooltip("mark:N", title="data_quality"),
                         alt.Tooltip("marked_frames:N", title="frame"),
                         alt.Tooltip("mark_detail:N", title="with")],
            )
        ]
        for i, g in enumerate(groups):
            out.append(
                alt.Chart().transform_filter(
                    (alt.datum.layer == "steady") & (alt.datum.cell_group == g))
                .mark_rule(strokeWidth=4)
                .encode(
                    x=x, x2="x2:Q", y=alt.value(-4 - 6 * i), color=colour,
                    tooltip=[alt.Tooltip("mark:N", title="data_quality"),
                             "cell_group",
                             alt.Tooltip("marked_frames:N", title="frames"),
                             alt.Tooltip("mark_detail:N",
                                         title="label (h since its segment began)")],
                )
            )
        return out

    def _stitched_rows(d):
        """The rows a stitched axis draws, and what to say about the rest.

        An unsplit run's flat files span the medium switches, so stitched
        beside the splits they would pool them: they are left
        out. Returns ``(rows, note, alone)``: ``note`` goes under a chart that
        still has the splits to draw; ``alone``, when the flat files were all
        that matched, is the one message shown instead.
        """
        if "earlier_unsplit" not in d.columns or not d["earlier_unsplit"].any():
            return d, None, None
        d = d.filter(~pl.col("earlier_unsplit"))
        if d.is_empty():
            return d, None, (
                "_Nothing to stitch: what matches the current selection is only "
                "the flat files an unsplit run left from before splits were "
                "declared, and stitching never puts them beside the splits. "
                "Untick stitching and pick `(unsplit)` to see them._"
            )
        return d, (
            "_Not stitched: the flat files an unsplit run left from before "
            "splits were declared. Untick stitching and pick `(unsplit)` to "
            "see them._"
        ), None

    def _gtime_tab():
        stitch = gtime_stitch_toggle.value
        clock = gtime_axis_select.value
        view = gtime_view_select.value
        notes = []
        if clock == "split_hours" and stitch:
            clock = "hours"
            notes.append(
                "_Stitched, every split would start at 0 h on top of the others, "
                "so the axis keeps the acquisition's own clock. Untick stitching "
                "to count from each split's first measured frame._"
            )
        hours = clock != "frame"
        w = float(gtime_bin_select.value)
        unit = "h" if hours else "frames"
        #: The bin as a reader says it: "1 frame", "10 frames", "0.5 h".
        bin_text = f"{w:g} {unit[:-1] if unit == 'frames' and w == 1 else unit}"
        metric = metric_select.value
        metric_label = {v: k for k, v in metric_select.options.items()}.get(
            metric, str(metric))
        cell_number = metric == _CELL_NUMBER
        if gtime_df.is_empty():
            return mo.callout(mo.md(
                "No `growth_time_analysis` time course for scope "
                f"`{scope_select.value}` (`time_analysis/all_positions_*.csv`)"
                + (" of a declared split" if gtime_stale_splits else "")
                + ". Run `friendchip growth_time_analysis` on this experiment."
            ), kind="warn"), notes
        have = set(gtime_df["metric"].unique().to_list())
        if metric not in have:
            return mo.md(
                f"_No time course for `{metric}`: `growth_time_analysis` writes "
                + ", ".join(f"`{m}`" for m in sorted(have))
                + ". Pick one of those as the growth metric in the sidebar._"
            ), notes
        d = gtime_df.filter(
            (pl.col("metric") == metric)
            & pl.col("channel").is_in(list(channel_multiselect.value))
        )
        if view == "position":
            d = d.filter(pl.col("position") == str(gtime_position_select.value))
        else:
            d = d.filter(pl.col("position").is_in(list(position_multiselect.value)))
        if not stitch:
            _note = split_note(d, what="time course")
            d = for_split(d)
        else:
            _note = None
            d, _stitch_note, _alone = _stitched_rows(d)
            if _alone:
                # The flat files were all there was: one message, in place
                # of the chart and of every note about it.
                return mo.md(_alone), []
            if _stitch_note:
                notes.append(_stitch_note)
        if d is None or d.is_empty():
            return (_note or mo.md("*Nothing matches the current selection.*")), notes
        faceted = (view == "level" and "level" in d.columns
                   and d["level"].is_not_null().any())
        if view == "level":
            # The per-level curves leave what the replicate gate left, as the
            # runner's did; the other two views keep it, as the runner's did.
            d = d.filter(pl.col("in_level_stats"))
            if faceted:
                _picked = set(gtime_level_select.value)
                d = d.filter(pl.col("level").map_elements(
                    lambda v: v is not None and format_level(v) in _picked,
                    return_dtype=pl.Boolean,
                ))
            if d.is_empty():
                return mo.md("_Nothing for that combination._"), notes
        if not faceted:
            d = d.with_columns(pl.lit(None).alias("level"))
        if hours and d["hours"].is_null().any():
            # Only a frame interval that is no interval leaves a row untimed.
            _untimed = sorted(
                d.filter(pl.col("hours").is_null())["position"].unique().to_list(),
                key=int)
            _why = (
                f"No hours for {', '.join(position_name(p) for p in _untimed)}: "
                "`Tiff/_frame_times.json` does not time every frame there, and "
                f"`{nominal_interval(config)[1]}`. Set it in "
                "`friendchip_config.json`, or put the axis on frames."
            )
            d = d.filter(pl.col("hours").is_not_null())
            if d.is_empty():
                return mo.callout(mo.md(_why), kind="warn"), notes
            notes.append(f"_{_why}_")
        if clock == "split_hours":
            d = d.with_columns(
                (pl.col("hours") - pl.col("hours").min().over("split")).alias("split_hours"))
        # The runner pools per `experiment_cell_group`: the
        # channel, or `<channel>-<CellType>` on a plate mixing orientations,
        # so two cell types on one fluorophore are two curves.
        keys = ["cell_group", "level", "split"]
        xcol = pl.col(clock).cast(pl.Float64)
        n_pos = 0
        n_windows = None
        if view == "position":
            # Frame by frame, as the runner drew it: no bin (an SD of windows
            # is not averaged over frames). A line breaks at a frame gap.
            agg, n_windows = position_time_course(
                d.with_columns(xcol.alias("x")), ["cell_group", "split"],
                band=not cell_number,
            )
            agg = agg.rename({"value": "y", "biomass_rate": "biomass"}).sort(
                keys + ["frame"]
            ).with_columns(
                (pl.col("frame").diff().fill_null(0) > 1)
                .cast(pl.Int32).cum_sum().over(keys).alias("segment")
            )
            by_pos = None
            spans_from = agg
        else:
            xbin = (xcol / w).floor() * w + (w / 2 if hours else 0.0)
            d = d.with_columns(xbin.alias("x"))
            # SPLIT is a key at every step: a stitched axis puts the splits
            # side by side, it never averages across a medium switch. Positions
            # are the replicates: one value per position per bin, then the mean
            # ± 1 SD across positions, the runner's band.
            by_pos, agg = time_course_bands(
                d.select(keys + ["position", "x", "value"]
                         + (["biomass_rate"] if cell_number else [])),
                keys,
            )
            # The most positions behind any one mean (a level's, not the plate's).
            n_pos = int(agg["n_positions"].max() or 0)
            # A bin resting on ONE position is that position, not a mean: it
            # keeps its faint trace and gets no bold line (the line breaks there).
            if by_pos["position"].n_unique() > 1:
                alone = agg.filter(pl.col("n_positions") < 2)
                agg = agg.filter(pl.col("n_positions") >= 2)
                if alone.height:
                    notes.append(
                        f"_{alone.height} bin(s) rest on one position: they show only "
                        "that position's faint trace, not a mean._"
                    )

            # GAPS: a new line segment wherever two consecutive bins of one
            # trace are more than a bin apart — between splits, before a
            # split's first full growth window, at a frame the export skipped —
            # so a line never bridges time nobody measured; the axis keeps it.
            def _segments(df, by):
                return df.sort(by + ["x"]).with_columns(
                    (pl.col("x").diff().fill_null(0) > 1.5 * w)
                    .cast(pl.Int32).cum_sum().over(by).alias("segment")
                )

            by_pos = _segments(by_pos, keys + ["position"])
            agg = _segments(agg.rename({"mean": "y"}), keys)
            spans_from = by_pos
        spans = (
            spans_from.group_by("split")
            .agg(pl.col("x").min().alias("x"), pl.col("x").max().alias("x2"))
            .sort("x")
        )
        order = spans["split"].to_list()
        consts = sorted({
            str(p) for p in d.filter(pl.col("time_source") == "constant")
            ["position"].to_list()
        }) if hours else []
        if consts:
            notes.append(
                f"_{len(consts)} position(s) are not timed by `Tiff/_frame_times.json` "
                "for every frame, so their hours are frame × "
                "`growth_analysis.time_between_images_min`: "
                + ", ".join(position_name(p) for p in consts) + "._"
            )
        levels = (
            d["level"].unique().to_list() if faceted else [None]
        )
        bands = (
            pl.concat([
                spans.with_columns(pl.lit(lv).alias("level")) for lv in levels
            ], how="diagonal_relaxed").with_columns(
                ((pl.col("x") + pl.col("x2")) / 2).alias("xmid"),
                pl.lit("band").alias("layer"),
            )
            if stitch else None
        )
        # Only the plotted columns, rounded: every row is inlined into the page.
        _mean_cols = [c for c in (
            *keys, "x", "y", "lo", "hi", "segment", "biomass", "sd", "n_positions",
            "sd_frame", "count", "position",
        ) if c in agg.columns]
        allrows = pl.concat(
            ([by_pos.rename({"value": "y"}).drop("biomass_rate", strict=False)
              .with_columns(pl.lit("pos").alias("layer"))] if by_pos is not None else [])
            + [agg.select(_mean_cols).with_columns(pl.lit("mean").alias("layer"))]
            + ([bands] if bands is not None else []),
            how="diagonal_relaxed",
        ).with_columns(pl.col(pl.Float64).round(4))
        show_pos = by_pos is not None
        if show_pos and allrows.height > _ROW_BUDGET:
            allrows = allrows.filter(pl.col("layer") != "pos")
            show_pos = False
            notes.append(
                "_At this bin there are too many points to draw every position's "
                "trace on the page; a coarser bin brings them back._"
            )
        if allrows.height > _ROW_BUDGET:
            return mo.md(
                f"_{allrows.height} points are more than the page can carry: "
                + ("untick stitching to draw one split." if view == "position" else
                   f"at a bin of {bin_text}; pick a coarser bin, fewer levels or "
                   "fewer positions.") + "_"
            ), notes
        # Where a mixed group's cell type is looked for: the channels the
        # identity's preset table binds (the door's own, `CHANNEL_COLORS`), and
        # every channel the time-course tables carry, drawn or not.
        _page_channels = sorted(
            {str(c) for c in gtime_df["channel"].unique().to_list()}
            | ({str(c) for c in CHANNEL_COLORS.get(colour_preset, {})}
               if isinstance(colour_preset, str) else set())
        )
        looks = {
            g: cell_group_look(g, c, colour_preset, channel_hex, cell_type_label,
                               _page_channels)
            for g, c in sorted(d.select(["cell_group", "channel"]).unique().iter_rows())
        }
        groups = list(looks)
        # data_quality's recorded switches and steady intervals, on this axis
        # and only within what the curves already span (`timeline_marks`).
        if hours:
            _hours_of = frame_clock(experiment_path, config, dict(
                d.select(["position", "time_source"]).unique().iter_rows()))
            _zero = float(d["hours"].min()) if clock == "split_hours" else 0.0

            def _x_of(frame):
                h = _hours_of(frame)
                return None if h is None else round(h - _zero, 4)
        else:
            def _x_of(frame):
                return float(frame)
        _ends = [v for c in ("x", "x2") if c in allrows.columns
                 for v in (allrows[c].min(), allrows[c].max()) if v is not None]
        marks, _line = timeline_marks(
            _timeline_verdict(), view=view, position=gtime_position_select.value,
            levels=levels, groups={g: looks[g][1] for g in groups}, x_of=_x_of,
            window=(min(_ends), max(_ends)),
        )
        notes.append(f"_data_quality's marks (advisory): {_line}_")
        if marks:
            allrows = pl.concat(
                [allrows, pl.DataFrame(marks, infer_schema_length=None)],
                how="diagonal_relaxed")
        label_expr = "datum.label"
        for g, (_hex, _label) in looks.items():
            label_expr = (
                f"datum.label === {json.dumps(g)} ? {json.dumps(_label)} : {label_expr}"
            )
        colour = alt.Color(
            "cell_group:N",
            scale=alt.Scale(domain=groups, range=[looks[g][0] for g in groups]),
            legend=alt.Legend(title="Cell type", labelExpr=label_expr),
        )
        x = alt.X(
            "x:Q",
            title={"hours": "h since imaging began",
                   "split_hours": "h since the split's first measured frame",
                   "frame": "Frame"}[clock],
            scale=alt.Scale(zero=False, nice=False),
        )
        y_title = f"{metric} (h⁻¹)"
        y = alt.Y("y:Q", title=y_title)
        layers = []
        if bands is not None:
            layers.append(
                alt.Chart().transform_filter(alt.datum.layer == "band")
                .mark_rect(color="#888888", opacity=0.08)
                .encode(x=x, x2="x2:Q")
            )
            layers.append(
                alt.Chart().transform_filter(alt.datum.layer == "band")
                .mark_text(baseline="top", dy=4, color="#888888", fontSize=11)
                .encode(x="xmid:Q", y=alt.value(0), text="split:N")
            )
        if show_pos:
            layers.append(
                alt.Chart().transform_filter(alt.datum.layer == "pos")
                .mark_line(strokeWidth=1, opacity=0.3)
                .encode(
                    x=x, y=y, color=colour,
                    detail=alt.Detail(["position:N", "split:N", "segment:N"]),
                    tooltip=["cell_group", "position", "split",
                             alt.Tooltip("x:Q", title=unit),
                             alt.Tooltip("y:Q", title="value")],
                )
            )
        mean_det = alt.Detail(["split:N", "segment:N"])
        # The band, as the runner shaded it: ± 1 SD across positions on a
        # pooled curve, ± 1 SD of the frame's windows on one position's.
        layers.append(
            alt.Chart()
            .transform_filter("datum.layer == 'mean' && isValid(datum.lo)")
            .mark_area(opacity=0.2).encode(
                x=x, y=alt.Y("lo:Q", title=y_title), y2="hi:Q", color=colour,
                detail=mean_det,
            )
        )
        _tips = (
            ["cell_group", "split", "sd_frame", "count"] if view == "position"
            else ["cell_group", "split", "sd", "n_positions"]
        )
        layers.append(
            alt.Chart().transform_filter(alt.datum.layer == "mean")
            .mark_line(
                point=alt.OverlayMarkDef(size=18) if view != "position" else False,
                strokeWidth=2.2,
            )
            .encode(
                x=x, y=y, color=colour, detail=mean_det,
                tooltip=_tips + [alt.Tooltip("x:Q", title=unit),
                                 alt.Tooltip("y:Q", title="mean")],
            )
        )
        if cell_number and "biomass" in agg.columns:
            # The whole channel's biomass-weighted rate, dashed beside the
            # cell-number rate, as the runner drew it.
            layers.append(
                alt.Chart()
                .transform_filter("datum.layer == 'mean' && isValid(datum.biomass)")
                .mark_line(strokeWidth=1.5, strokeDash=[6, 3])
                .encode(
                    x=x, y=alt.Y("biomass:Q", title=y_title), color=colour,
                    detail=mean_det,
                    tooltip=["cell_group", "split", alt.Tooltip("x:Q", title=unit),
                             alt.Tooltip("biomass:Q", title="biomass rate")],
                )
            )
            notes.append(
                "_Dashed: the whole channel's biomass-weighted rate, the "
                "cell-number rate's other term (cell number = biomass rate − "
                "the drift of the mean cell area)._"
            )
        if marks:
            layers += _mark_layers(marks, x, colour, groups)
        where = (
            "the splits stitched in order (" + " → ".join(o or "unsplit" for o in order) + ")"
            if stitch else f"split {split_select.value}"
        )
        if view == "position":
            _pos_name = position_name(gtime_position_select.value) \
                if str(gtime_position_select.value).isdigit() \
                else str(gtime_position_select.value)
            title = (
                f"Growth rate over time — {_pos_name}"
                + ("" if cell_number else " (± 1 SD of the frame's windows)")
            )
            _bin = "frame by frame, as written (the bin does not apply)"
            if n_windows is not None and n_windows.height:
                notes.append(
                    "_n, the windows counted over the curve's frames (the "
                    "table's `count`): " + "; ".join(
                        f"{looks[g][1] if g in looks else g} "
                        f"({s or 'unsplit'}) {n}"
                        # The splits in the order they were acquired, as on
                        # the chart.
                        for g, s, n in sorted(
                            n_windows.select(
                                ["cell_group", "split", "n_windows"]).iter_rows(),
                            key=lambda r: order.index(r[1]) if r[1] in order else len(order),
                        )
                    ) + "._"
                )
        elif view == "pooled":
            title = (
                f"Growth rate over time — every position pooled, every level, "
                f"up to {n_pos} position(s) (± 1 SD across positions)"
            )
            _bin = f"bins of {bin_text}"
        else:
            title = (
                f"Growth rate over time — the mean of up to {n_pos} position(s) "
                "per level (± 1 SD across positions)"
            )
            _bin = f"bins of {bin_text}"
        chart = alt.layer(*layers, data=allrows).properties(
            width=820, height=300 if len(levels) == 1 else 200)
        if faceted:
            chart = chart.facet(row=level_row(title=AXIS_SHORT)).resolve_scale(y="shared")
        chart = chart.properties(title=alt.TitleParams(
            title,
            subtitle=f"{metric_label}; {where}; {_bin}; "
                     "lines break where nothing was measured",
            # Room for the steady bars drawn over the plot.
            **({"offset": 10 + 6 * len(groups)}
               if any(m["layer"] == "steady" for m in marks) else {}),
        ))
        name = "_".join(
            str(p) for p in (
                "growth_over_time", metric, scope_select.value,
                "stitched" if stitch else split_select.value,
                _pos_name if view == "position" else view,
            )
        )
        return figure(chart, name, gtime_font), notes

    _chart, _notes = _gtime_tab()
    _gone = [
        f"{position_name(p)} {cell_type_label(c, colour_preset)} ({s or 'unsplit'})"
        for p, c, s in gtime_gated_out if str(p).isdigit()
    ]
    _view = gtime_view_select.value
    gtime_content = mo.vstack([
        mo.md("""
        The mean growth rate frame by frame, from `growth_time_analysis`'s
        per-position time course (`all_positions_*.csv`), for the sidebar's
        scope and metric, with the stage's own spread. **Per level** and **all
        positions pooled**: each position's frames are averaged within a bin;
        the bold line is the mean across positions ± 1 SD across positions
        (the spread of the per-position means, not a confidence interval:
        positions are technical replicates), and the faint lines are the
        positions. At the Frame axis with a 1-frame bin it is the stage's
        curve. **One position**: that position's frame mean ± the SD of that
        frame's windows, frame by frame as the table holds it, with the windows
        counted. The cell-number rate carries the whole channel's biomass rate
        dashed beside it.

        **Stitched**, every split is placed on one axis in the order it was
        acquired, each in its shaded band. Splits are sequential medium
        switches, so each split stays its own trace and its own mean: nothing
        is averaged across a switch. Unticked, the panel shows the sidebar's
        split alone. Lines break wherever no growth window covers a stretch
        (between splits, a split's first frames before its first full window, a
        frame the export skipped), and the axis keeps that gap at its real
        size. A transient after a switch is read here, as a trajectory.

        **data_quality's marks** are advisory, read from its verdict as
        recorded: a line at each medium-switch candidate and at each switch
        declared when it ran, and a thin bar over the plot, in the cell type's
        colour, where the growth depth profile was recorded steady. They never
        move a split, a window or an axis; the line under the chart says what
        was recorded.
        """),
        gtime_view_select,
        mo.hstack([gtime_axis_select, gtime_bin_select, gtime_stitch_toggle],
                  justify="start", align="center"),
        gtime_position_select if _view == "position" else gtime_level_select,
        _chart,
        *[mo.md(n) for n in _notes],
        mo.md(
            (f"_Left out by the sparse-cell / declared gate (named in the "
             f"sidebar): {', '.join(_gone)}._") if _view == "level" else
            ("_Kept in this view, as `growth_time_analysis` keeps them in its "
             "per-position and all-positions curves; the per-level view leaves "
             f"them (the sparse-cell / declared gate): {', '.join(_gone)}._")
        ) if _gone else mo.md(""),
        mo.md(
            "_Not read: `time_analysis/` folder(s) of splits "
            "splits.split_ranges does not declare (an earlier run's output): "
            + ", ".join(f"`{s}`" for s in gtime_stale_splits) + "._"
        ) if gtime_stale_splits else mo.md(""),
    ])
    return (gtime_content,)


# ─── Tab — Rate agreement ────────────────────────────────────────────────────
# growth_analysis's two agreement checks, read off the scope's growth table
#: every chamber, the sparse ones hollow, as the stage drew them.
@app.cell(hide_code=True)
def _(
    agreement_font,
    alt,
    biomass_weighted_agreement,
    cell_number_agreement,
    cell_number_font,
    cell_type_label,
    cell_type_legend,
    channel_hex,
    colour_preset,
    config,
    figure,
    figure_name,
    for_split,
    growth_df,
    mo,
    pl,
    position_multiselect,
    position_name,
    scope_select,
    sparse_threshold,
    split_note,
):
    #: The stage's ±band (h⁻¹), the statistic's own default
    #: (`BIOMASS_WEIGHTED_GAP_PER_HOUR`, held to the stage by a test).
    _BAND = 0.01
    _RATE_NAMES = {
        "growth_rate": "Positive-only windows",
        "growth_rate_all_windows": "All windows (signed)",
    }

    def _with_names(d):
        def _pos(p):
            s = str(p)
            return position_name(s) if s.isdigit() else s

        return d.with_columns(
            pl.col("position").map_elements(_pos, return_dtype=pl.String).alias("label"),
            pl.col("channel").map_elements(
                lambda c: cell_type_label(c, colour_preset), return_dtype=pl.String,
            ).alias("cell_type"),
        )

    def _pair(pts, x, y, x_title, y_title, gap_title, title, channels, *,
              named=None, medians=None):
        """An identity panel over a gap panel, as the stage's figures: the
        identity line with its ±band, then the gap against the x rate, where
        the band is legible. Sparse chambers hollow."""
        lo = float(min(pts[x].min(), pts[y].min()))
        hi = float(max(pts[x].max(), pts[y].max()))
        pad = max(0.05 * (hi - lo), 2 * _BAND)
        x0, x1 = lo - pad, hi + pad
        glim = max(2.5 * _BAND, 1.15 * float(pts["gap"].abs().max()))
        xs = alt.Scale(domain=[x0, x1], nice=False)
        colour = alt.Color(
            "channel:N",
            scale=alt.Scale(domain=channels,
                            range=[channel_hex(c, colour_preset) for c in channels]),
            # The domain is the growth table's channels, the fluorophores (a
            # mixed plate's groups are never in it); the legend names each.
            legend=cell_type_legend(colour_preset, channels=channels),
        )
        tips = ["label:N", "cell_type:N", alt.Tooltip(f"{x}:Q", format=".4f"),
                alt.Tooltip(f"{y}:Q", format=".4f"), alt.Tooltip("gap:Q", format="+.4f"),
                "sparse:N"]

        def _points(y_field, scale, y_axis_title):
            enc = {"x": alt.X(f"{x}:Q", scale=xs, title=x_title),
                   "y": alt.Y(f"{y_field}:Q", scale=scale, title=y_axis_title),
                   "color": colour, "tooltip": tips}
            return [
                alt.Chart(pts).transform_filter("!datum.sparse")
                .mark_point(filled=True, size=50, opacity=0.9).encode(**enc),
                alt.Chart(pts).transform_filter("datum.sparse")
                .mark_point(filled=False, size=50, strokeWidth=1.5).encode(**enc),
            ]

        diag = pl.DataFrame({"x": [x0, x1]}).with_columns(
            (pl.col("x") - _BAND).alias("lo"), (pl.col("x") + _BAND).alias("hi"))
        ys = alt.Scale(domain=[x0, x1], nice=False)
        identity = alt.layer(
            alt.Chart(diag).mark_area(color="#d9d9d9").encode(
                x=alt.X("x:Q", scale=xs, title=x_title),
                y=alt.Y("lo:Q", scale=ys, title=y_title), y2="hi:Q"),
            alt.Chart(diag).mark_line(color="dimgray", strokeDash=[5, 3]).encode(
                x=alt.X("x:Q", scale=xs), y=alt.Y("x:Q", scale=ys)),
            *_points(y, ys, y_title),
        ).properties(title=title, width=330, height=330)
        flat = pl.DataFrame({"x": [x0, x1], "lo": [-_BAND, -_BAND], "hi": [_BAND, _BAND],
                             "zero": [0.0, 0.0]})
        gs = alt.Scale(domain=[-glim, glim], nice=False)
        layers = [
            alt.Chart(flat).mark_area(color="#d9d9d9").encode(
                x=alt.X("x:Q", scale=xs, title=x_title),
                y=alt.Y("lo:Q", scale=gs, title=gap_title), y2="hi:Q"),
            alt.Chart(flat).mark_line(color="dimgray", strokeDash=[5, 3]).encode(
                x=alt.X("x:Q", scale=xs), y=alt.Y("zero:Q", scale=gs)),
            *_points("gap", gs, gap_title),
        ]
        if medians is not None and not medians.is_empty():
            layers.append(alt.Chart(medians).mark_rule(strokeWidth=1.5).encode(
                y=alt.Y("median_gap:Q", scale=gs), color=colour,
                tooltip=["channel:N", alt.Tooltip("median_gap:Q", format="+.4f")]))
        if named is not None and not named.is_empty():
            layers.append(alt.Chart(named).mark_text(align="left", dx=7, fontSize=10)
                          .encode(x=alt.X(f"{x}:Q", scale=xs), y=alt.Y("gap:Q", scale=gs),
                                  text="label:N", color=colour))
        gap = alt.layer(*layers).properties(width=330, height=220)
        return alt.vconcat(identity, gap)

    def _agreement_tab():
        d = for_split(growth_df)
        if d is None or d.is_empty():
            return split_note(growth_df, what="growth table") or mo.callout(
                mo.md("Growth data not available."), kind="warn")
        if "position" in d.columns and position_multiselect.value:
            d = d.filter(
                pl.col("position").cast(pl.String).is_in(list(position_multiselect.value)))
        min_cells = sparse_threshold(config)
        blocks = [mo.md(
            "growth_analysis's agreement checks of this split's growth table, one "
            "point per chamber (position × cell type). Every chamber is drawn, as "
            "the stage drew them: one below "
            f"`growth_analysis.min_cells_per_frame` ({min_cells:g} cells per frame) "
            "is hollow (its mean is not a replicate, so its gap is shown but is "
            f"not a finding). The grey band is ±{_BAND:g} h⁻¹."
        )]

        gaps = biomass_weighted_agreement(d, min_cells, band=_BAND)
        if gaps.is_empty():
            blocks.append(mo.callout(mo.md(
                "No chamber has both a reported rate and its biomass-weighted twin "
                "(a growth table from before those columns): re-run "
                "`growth_analysis`."), kind="info"))
        else:
            gaps = _with_names(gaps)
            channels = sorted(gaps["channel"].unique().to_list())
            panels = []
            for metric, name in _RATE_NAMES.items():
                sub = gaps.filter(pl.col("metric") == metric)
                if sub.is_empty():
                    continue
                n_over = sub.filter(pl.col("over_threshold") & ~pl.col("sparse")).height
                panels.append(_pair(
                    sub, "reported", "biomass_weighted", f"{name}: reported (h⁻¹)",
                    "Biomass-weighted rate (h⁻¹)", "Biomass-weighted − reported (h⁻¹)",
                    f"{name}: {n_over} of {sub.height} outside the band", channels,
                    named=sub.filter(pl.col("over_threshold")),
                ))
            chart = alt.hconcat(*panels).properties(
                title="Reported vs biomass-weighted growth rate, one point per position")
            over = gaps.filter(pl.col("over_threshold")).select(
                "label", "cell_type", "metric", "reported", "biomass_weighted", "gap",
                "sparse").sort(["metric", "label"])
            blocks += [
                mo.md("### Reported vs biomass-weighted rate"),
                figure(chart, figure_name("growth_rate_biomass_weighted_agreement",
                                          scoped=True), agreement_font),
                mo.md(
                    "_Weighting each window by the cell's area moves the rate when "
                    "big and small cells grow at different rates; a chamber "
                    "outside the band is named on the gap panel and listed "
                    "below._"
                ),
                (mo.ui.table(over, selection=None) if not over.is_empty()
                 else mo.md("_No chamber outside the band._")),
            ]

        blocks.append(mo.md("### Biomass-weighted vs cell-number rate"))
        if scope_select.value != "whole_chamber":  # scope-door-exempt: template copy
            blocks.append(mo.callout(mo.md(
                "Drawn for the whole chamber only: a cell-number rate needs a "
                "closed population, which an interface subset is not. Pick the "
                "whole chamber as the analysis scope."), kind="info"))
            return mo.vstack(blocks)
        points, medians = cell_number_agreement(d, min_cells)
        if points.is_empty():
            blocks.append(mo.callout(mo.md(
                "No chamber has the cell-number rate (a growth table from before "
                "that column, or too few frames holding cells): re-run "
                "`growth_analysis`."), kind="info"))
            return mo.vstack(blocks)
        points = _with_names(points)
        channels = sorted(points["channel"].unique().to_list())
        med_text = "; ".join(
            f"{cell_type_label(r['channel'], colour_preset)} {r['median_gap']:+.3f}"
            for r in medians.sort("channel").iter_rows(named=True)
            if r["median_gap"] is not None
        ) or "none"
        chart = _pair(
            points, "biomass", "cell_number",
            "Biomass-weighted rate, whole channel (h⁻¹)", "Cell-number rate (h⁻¹)",
            "Cell number − biomass-weighted (h⁻¹)",
            f"Median gap (h⁻¹): {med_text}", channels, medians=medians,
        ).properties(title="Biomass-weighted vs cell-number growth rate, one point "
                     "per position")
        blocks += [
            figure(chart, figure_name("growth_rate_cell_number_agreement"),
                   cell_number_font),
            mo.md(
                "_On the identity line the mean cell size held steady; above it "
                "cells divided faster than they grew (reductive division), below "
                "it they grew without dividing (elongation). The gap is "
                "−d ln(mean cell area)/dt; one chamber's over a short split is "
                "noisy, so each cell type's line is the median over its chambers "
                "that are not sparse._"
            ),
        ]
        return mo.vstack(blocks)

    agreement_content = _agreement_tab()
    return (agreement_content,)


# ─── Tab 3 — Dose–Response ────────────────────────────────────────────────────
# Split like Tab 5: widgets in their own cell, values read only downstream.
@app.cell(hide_code=True)
def _(DOSE_NA, DOSE_REFUSAL, DOSE_SHORT, mo):
    # The SEM is over growth-table rows, one per position x channel x split, so
    # across chambers, never cells. The branch below keys on the
    # substring "by position" of the other option.
    dose_agg_sel = mo.ui.radio(
        options=["mean ± SEM (across chambers)", "mean ± SD (by position)"],
        value="mean ± SEM (across chambers)",
        label="Aggregation",
    )
    # Both are dose-response operations: they need the dose, an ordered numeric
    # factor with a zero, which a categorical grouping factor is not; where the
    # experiment binds a dose apart from the grouping axis, they read that dose
    # and not the grouping level.
    dose_normalise_toggle = mo.ui.switch(
        label=f"Normalise to {DOSE_SHORT}=0" + DOSE_NA,
        value=False,
        disabled=DOSE_REFUSAL is not None,
    )
    dose_greulich_toggle = mo.ui.switch(
        label="Greulich 2015 fit" + DOSE_NA,
        value=False,
        disabled=DOSE_REFUSAL is not None,
    )
    return (
        dose_agg_sel,
        dose_greulich_toggle,
        dose_normalise_toggle,
    )


@app.cell(hide_code=True)
def _(
    AXIS_NUMERIC,
    AXIS_SHORT,
    CHANNEL_COLORS,
    DOSE_APART,
    DOSE_AXIS,
    DOSE_REFUSAL,
    DOSE_SHORT,
    LEVEL_GROUP_NAME,
    alt,
    as_cell_groups,
    cell_group_hexes,
    channel_hex,
    channel_multiselect,
    dose_agg_sel,
    dose_font,
    dose_frame,
    dose_greulich_toggle,
    dose_normalise_toggle,
    dose_view,
    dose_x,
    figure,
    figure_name,
    fit_greulich,
    growth_view,
    level_x,
    metric_select,
    mo,
    no_baseline_note,
    normalise_to_baseline,
    pl,
    cell_type_label,
    cell_type_legend,
    colour_preset,
    dunnett_identity,
    position_number,
):
    def _dose_response_tab():
        if growth_view.is_empty() or not (
            {"growth_rate", "growth_rate_all_windows"} & set(growth_view.columns)
        ):
            return mo.callout(mo.md("Growth data not available."), kind="warn")

        available_channels = sorted(growth_view["channel"].drop_nulls().unique().to_list())

        metric = metric_select.value or "growth_rate_all_windows"
        selected_channels = channel_multiselect.value or available_channels

        controls = mo.hstack(
            [
                dose_agg_sel,
                dose_normalise_toggle,
                dose_greulich_toggle,
            ],
            align="start",
        )
        #: A dose bound apart from the grouping axis that cannot be fitted (not
        #: a numeric varying factor, or a position without a dose or a level):
        #: said on the tab, and the grouping level drawn as before.
        refusal = (
            mo.callout(mo.md(
                f"**No dose-response fit:** {DOSE_REFUSAL.rstrip('.')}."
            ), kind="warn")
            if dose_view["apart"] and DOSE_REFUSAL else mo.md("")
        )
        #: The dose the curve is a response to: with a dose bound
        #: apart from the grouping axis, `level` holds each position's DOSE and,
        #: within each level of the grouping factor, `channel` is the runner's
        #: per-level group (`dose_frame`, `growth_model._group_by_level`), so
        #: the points, the normalisation to dose 0 and the fit are per
        #: (channel, level), as `growth_model` fits the experiment.
        within = dose_view["within"] if DOSE_APART else None
        rows = growth_view.filter(pl.col("channel").is_in(selected_channels))
        # The runner's group first, (channel, cell type), so a plate mixing
        # orientations never pools two cell types into one curve; the
        # grouping level is laid over it after, as `growth_model` does.
        rows = as_cell_groups(rows, dunnett_identity, position_number)
        df_plot = dose_frame(rows, dose_view) if DOSE_APART else rows
        if DOSE_APART and (
            df_plot.is_empty() or not df_plot["level"].is_not_null().any()
        ):
            return mo.callout(
                mo.md(
                    f"No `{DOSE_AXIS['name']}` dose for these positions. This view "
                    "draws growth against the factor bound to "
                    "`analysis.factors.dose`; run `friendchip growth_analysis` so "
                    "`factors.csv` is written."
                ),
                kind="warn",
            )
        if "level" not in df_plot.columns or not df_plot["level"].is_not_null().any():
            return mo.callout(
                mo.md(
                    f"No {AXIS_SHORT} levels found. This view groups positions by "
                    "the factor bound to `analysis.factors.group_by`; run "
                    "`friendchip growth_analysis` so `factors.csv` is written."
                ),
                kind="warn",
            )
        if "base_channel" not in df_plot.columns:
            df_plot = df_plot.with_columns(
                pl.col("channel").alias("base_channel"),
                pl.lit(None, dtype=pl.String).alias("group_level"),
            )
        fit_df = df_plot
        #: The cell groups drawn, each in its cell type's colour, never its
        #: fluorophore's (`cell_group_hexes`): the channel on a usual plate.
        drawn_groups = sorted(
            str(g) for g in df_plot["base_channel"].drop_nulls().unique().to_list()
        )
        keys = ["channel", "base_channel", "group_level"]
        groups = df_plot.select(keys).unique()
        group_of = {k: (b, lv) for k, b, lv in groups.iter_rows()}

        def group_name(key):
            # A legend's words for a group: its cell type, and its level.
            base, lv = group_of.get(key, (key, None))
            label = cell_type_label(base, colour_preset)
            if lv is None:
                return label
            return LEVEL_GROUP_NAME.format(base=label, factor=within, level=lv)

        y_label = metric
        baseline_note: object = mo.md("")
        if dose_normalise_toggle.value:
            df_plot, y_label, _left_out = normalise_to_baseline(
                df_plot, metric, DOSE_AXIS
            )
            y_metric = "_normalised" if "_normalised" in df_plot.columns else metric
            _note = no_baseline_note(
                _left_out, DOSE_SHORT,
                name=group_name,
                consequence=", so the normalised view leaves it out",
            )
            if _note:
                baseline_note = mo.callout(mo.md(_note), kind="warn")
            if df_plot.is_empty():
                return mo.vstack([controls, refusal, baseline_note])
        else:
            y_metric = metric

        by_pos = "position" in df_plot.columns
        if "by position" in dose_agg_sel.value and by_pos:
            pos_means = (
                df_plot.group_by([*keys, "position", "level"])
                .agg(pl.col(y_metric).mean())
            )
            agg = (
                pos_means.group_by([*keys, "level"])
                .agg(
                    pl.col(y_metric).mean().alias("mean"),
                    pl.col(y_metric).std(ddof=1).alias("sd"),
                    pl.col("position").n_unique().alias("n"),
                )
                .with_columns(pl.col("sd").alias("sem"))
            )
            err_label = "SD of position means"
        else:
            agg = (
                df_plot.group_by([*keys, "level"])
                .agg(
                    pl.col(y_metric).mean().alias("mean"),
                    pl.col(y_metric).std(ddof=1).alias("_std"),
                    pl.col(y_metric).count().alias("_n"),
                )
                .with_columns(
                    (pl.col("_std") / pl.col("_n").cast(pl.Float64).sqrt()).alias("sem")
                )
                .drop(["_std", "_n"])
            )
            err_label = "SEM"

        scheme = colour_preset
        # Where a mixed group's cell type is looked for: the growth table's
        # channels and the preset table's (the identity door's).
        _page_channels = sorted(
            {str(c) for c in growth_view["channel"].drop_nulls().unique().to_list()}
            | ({str(c) for c in CHANNEL_COLORS.get(colour_preset, {})}
               if isinstance(colour_preset, str) else set())
        )
        color_domain = drawn_groups
        color_range = cell_group_hexes(color_domain, scheme, channel_hex,
                                       cell_type_label, _page_channels)
        color_scale = alt.Scale(domain=color_domain, range=color_range)
        #: Colour is the group's cell type at every level; a level is told
        #: apart by its point shape, and each line names its group.
        colour = alt.Color(
            "base_channel:N", scale=color_scale,
            legend=cell_type_legend(colour_preset, channels=color_domain),
        )
        per_level = (
            {"shape": alt.Shape("group_level:N", title=within)} if within else {}
        )
        group_tip = alt.Tooltip("group:N", title="Group")

        agg_err = agg.with_columns([
            (pl.col("mean") - pl.col("sem").fill_null(0)).alias("ymin"),
            (pl.col("mean") + pl.col("sem").fill_null(0)).alias("ymax"),
            pl.col("channel").map_elements(group_name, return_dtype=pl.String)
            .alias("group"),
        ])

        # The x: the dose bound apart from the grouping axis (a number by the
        # verdict), else the grouping level through its one door. A categorical
        # level is plotted `:N` in its declared order — grouping and per-level
        # comparison are the right instruments for named levels; only the FIT
        # is refused.
        _x = dose_x if DOSE_APART else level_x
        if DOSE_APART:
            agg_err = agg_err.rename({"level": "dose"})
        elif not AXIS_NUMERIC:
            agg_err = agg_err.with_columns(pl.col("level").cast(pl.String))

        line = alt.Chart(agg_err).mark_line(point=True, strokeWidth=2.8).encode(
            x=_x(),
            y=alt.Y("mean:Q", title=y_label),
            color=colour,
            detail="channel:N",
            tooltip=[group_tip, alt.Tooltip("mean:Q", format=".3g")],
            **per_level,
        )
        error_bars = alt.Chart(agg_err).mark_rule(strokeWidth=1.5, opacity=0.85).encode(
            x=_x(),
            y=alt.Y("ymin:Q"),
            y2="ymax:Q",
            color=colour,
            detail="channel:N",
        )

        layers: list = [line, error_bars]

        greulich_results_df = pl.DataFrame()
        if dose_greulich_toggle.value and DOSE_REFUSAL is None:
            greulich_results_df, curve_df = fit_greulich(fit_df, DOSE_AXIS, metric)
            if not curve_df.is_empty():
                # The fit is to growth ÷ that channel's own level-0 mean, so the curve
                # is dimensionless and sits near 1.0 at level 0. Layered unchanged onto
                # a raw h⁻¹ axis it drew a curve from ~1.0 over observations whose
                # baseline may be 0.2 h⁻¹ — the same shape in the wrong units, on an
                # axis labelled after the observations. Each channel is put
                # back through ITS OWN baseline; one global rescale cannot, because the
                # baselines differ per channel.
                if not dose_normalise_toggle.value and "baseline" in curve_df.columns:
                    curve_df = curve_df.with_columns(
                        (pl.col("value") * pl.col("baseline")).alias("value")
                    ).drop_nulls("value")
                if not curve_df.is_empty():
                    curve_df = curve_df.join(groups, on="channel", how="left").with_columns(
                        pl.col("channel").map_elements(group_name, return_dtype=pl.String)
                        .alias("group")
                    )
                    if DOSE_APART:
                        curve_df = curve_df.rename({"level": "dose"})
                    fit_line = alt.Chart(curve_df).mark_line(
                        strokeDash=[5, 3], strokeWidth=2.2
                    ).encode(
                        x=_x(),
                        y=alt.Y("value:Q", title=y_label),
                        color=colour,
                        detail="channel:N",
                        tooltip=[group_tip],
                    )
                    layers.append(fit_line)

        if dose_normalise_toggle.value:
            ref_df = pl.DataFrame({"y": [1.0]})
            ref_line = alt.Chart(ref_df).mark_rule(
                color="black", strokeDash=[4, 4], opacity=0.5
            ).encode(y="y:Q")
            layers.append(ref_line)

        if DOSE_APART:
            title = (
                f"Dose–response to {DOSE_SHORT}"
                + (f", one curve per {within} level" if within else "")
                + f"  ({err_label} error bars)"
            )
        elif AXIS_NUMERIC and not dose_view["apart"]:
            # The grouping level is the dose only when no other factor is.
            title = f"Dose–response  ({err_label} error bars)"
        else:
            title = f"Growth rate by {AXIS_SHORT}  ({err_label} error bars)"
        chart = figure(
            alt.layer(*layers)
            .properties(title=title, width=620, height=420)
            .resolve_scale(color="shared"),
            figure_name("dose_response", metric, scoped=True),
            dose_font,
        )

        fit_section: object
        if dose_greulich_toggle.value and not greulich_results_df.is_empty():
            disp_cols = [
                c for c in ("channel", "half_inhibition_dose",
                            "half_inhibition_dose_extrapolated", "IC50", "IC50_se",
                            "lambda0_star", "R2", "status")
                if c in greulich_results_df.columns
            ]
            #: The fit here is the notebook's own, on whichever metric the
            #: sidebar names. `growth_model` fits four of the six (its
            #: `greulich_model_results_<token>*.csv`); on the cell-number and
            #: whole-channel rates it has NO fit (user decision), so
            #: the reader is told there is nothing on disk to compare with.
            _runner_token = {
                "growth_rate": "positive_only",
                "growth_rate_all_windows": "all_windows",
                "growth_rate_biomass_weighted_positive_only":
                    "positive_only_biomass_weighted",
                "growth_rate_biomass_weighted_all_windows":
                    "all_windows_biomass_weighted",
            }.get(metric)
            _provenance = mo.md(
                f"_This notebook's own fit on `{metric}`. The runner's fit on the "
                f"same metric is `growth_model/…/greulich_model_results_"
                f"{_runner_token}*.csv`._"
                if _runner_token else
                f"_This notebook's own fit on `{metric}`. **No `growth_model` fit "
                "exists for this metric** — the runner fits the two reported "
                "rates and their biomass-weighted twins only — so there is no "
                "stored verdict to compare this curve with._"
            )
            #: Which factor each curve is a response to, and within what.
            _against = mo.md(
                f"_Fitted against the dose, `{DOSE_AXIS['name']}`"
                + (f", one curve per channel and `{within}` level, as "
                   "`growth_model` fits an experiment that varies a factor "
                   "beside the dose (its table writes the level beside the "
                   "channel)" if within else "")
                + "._"
            ) if DOSE_APART else mo.md("")
            fit_section = mo.vstack([
                mo.md("#### Greulich fit parameters"),
                _provenance,
                _against,
                mo.md(
                    "_Read the potency from `half_inhibition_dose`, the dose that "
                    "halves growth = IC50\\*·(1 + ρ²)/(2ρ), where ρ = `lambda0_star` = "
                    "λ0\\*/λ0 (dimensionless); blank when the curve never halves "
                    "within 10× the top dose. `half_inhibition_dose_extrapolated` is "
                    "**true** when it lies past the highest level tested — an "
                    "extrapolation of the curve, not a measured dose. `IC50` is "
                    "Greulich's concentration scale IC50\\*, equal to the half dose "
                    "only at ρ = 1, so it compares across strains only together "
                    "with ρ._"
                ),
                mo.ui.table(greulich_results_df.select(disp_cols), selection=None),
            ])
        else:
            fit_section = mo.md("")

        return mo.vstack([controls, refusal, baseline_note, chart, fit_section])

    tab3_content = _dose_response_tab()
    return (tab3_content,)


# ─── The lineage join — a mask LABEL is not a track id ───────────────────────
@app.cell(hide_code=True)
def _(pl, position_name, position_number, re):
    #: What the sidebar's growth metric is called in the per-cell lineage table.
    #: `growth_rate_perHour` is the median of ALL a track's windows, filed by its
    #: sign: a negative median lands in `growth_rate_perHour_neg` instead (unless
    #: no track is non-negative, when it stays here). So it is the closest
    #: per-cell column to the sidebar's positive-only trajectory, not the same
    #: metric. `growth_rate_sliding_window` is the signed rate of
    #: EVERY window.
    LINEAGE_METRIC_COLUMNS = {
        "growth_rate": "growth_rate_perHour",
        "growth_rate_all_windows": "growth_rate_sliding_window",
    }

    def lineage_dir_for(experiment_path, position, channel, split):
        """``(lineage directory, why none)`` for one position × channel × split:
        the ONE door for it.

        A tree tracked per split has ``Tracking/<pos>/<channel>/[<split>/]lineage``;
        it keeps the config's own spelling (`SplitA`) while the sidebar carries
        the sanitised token (`splita`) every analysis table uses, so the split
        directory is matched case-insensitively.

        A tree tracked once over the whole movie (its `lineage/lineage_manifest.json`
        records the layout `whole_movie` and a span) holds every split's rows in
        one table, so a split is read from the tables growth_analysis cut out of
        it, `lineage/splits/<split>/`, and only while that cut's `_split_cut.json`
        names cut rule P2, a window, and the movie table it was cut from as that
        table is now (its name, size and modification time). Never the movie's
        own table: that would pool the splits. Otherwise the directory is None
        and the reason is said in the runners' words, against the window the
        config declares the split over at this position now: a split declared
        outside the span the movie was tracked over names tracking and lineage,
        which growth_analysis would refuse to cut it for, and a cut
        of a split moved since names growth_analysis. A copy of
        `friendchip.runners._helpers.lineage_outputs.split_lineage`,
        `stale_cut_reason`, `left_out_cut_advice`, `stale_cut_refusal` and
        `declared_cut_window` (a
        template cannot import FriendChip), held to them by
        `test_notebook_templates`.

        ``(unsplit)``, which the sidebar always offers, is the channel's root
        only while the config declares no split. Over declared splits the root
        (the whole movie's table, or an unsplit run's left beside the split
        folders) runs through every medium switch, so a slope fitted to one of
        its tracks spans them, and no stage reads it as the unsplit run. It is
        refused, the declared splits named to pick from.
        """
        import hashlib
        import json

        if experiment_path is None or not position or not channel:
            return None, ""
        pos = str(position)
        # A number is named through the one door (a chamber's 10402 is the
        # folder `Pos04-02`); a folder name is taken as it is.
        pos_dir = position_name(pos) if pos.isdigit() else pos
        channel_dir = experiment_path / "Tracking" / pos_dir / str(channel)
        # lineage-door-exempt: template copy (cannot import FriendChip)
        root = channel_dir / "lineage"
        try:
            _cfg = json.loads(
                (experiment_path / "friendchip_config.json").read_text("utf-8")
            )
        except (OSError, ValueError):
            _cfg = {}
        if not isinstance(_cfg, dict):
            _cfg = {}

        def _section(name):
            value = _cfg.get(name)
            return value if isinstance(value, dict) else {}

        def _declared_splits():
            # `_resolve_split_ranges`: an entry without a two-number range is
            # no split.
            found = []
            ranges = _section("splits").get("split_ranges", [])
            for item in ranges if isinstance(ranges, list) else []:
                if not isinstance(item, dict):
                    continue
                rng = item.get("range")
                if not (isinstance(rng, list) and len(rng) == 2):
                    continue
                try:
                    found.append(
                        (str(item.get("name", "split")), int(rng[0]), int(rng[1]))
                    )
                except (TypeError, ValueError):
                    continue
            return found

        if not split or str(split) == "(unsplit)":
            names = [name for name, _first, _last in _declared_splits()]
            if names:
                return None, (
                    "(unsplit) is one table over every declared split "
                    f"({', '.join(names)}), where a track, and a slope fitted to "
                    "it, runs on through a medium switch: pick one of these "
                    "splits in the sidebar"
                )
            return root, ""
        try:
            record = json.loads((root / "lineage_manifest.json").read_text("utf-8"))
        except (OSError, ValueError):
            record = {}
        span = record.get("span") if isinstance(record, dict) else None
        whole_movie = (
            isinstance(record, dict) and record.get("layout") == "whole_movie"
            and isinstance(span, list) and len(span) == 2
            and all(isinstance(v, int) and not isinstance(v, bool) for v in span)
            and span[0] <= span[1]
        )
        if not whole_movie:
            split_dir = next(
                (p for p in (channel_dir.iterdir() if channel_dir.is_dir() else [])
                 if p.is_dir() and p.name.lower() == str(split).lower()),
                channel_dir / str(split),
            )
            # lineage-door-exempt: template copy (cannot import FriendChip)
            return split_dir / "lineage", ""

        def _key(name):
            return re.sub(r"[^0-9a-z+-]+", "", str(name).strip().lower())

        def _frame_range(raw):
            # `_parse_frame_range`
            if isinstance(raw, (list, tuple)) and len(raw) == 2:
                try:
                    start = max(1, int(raw[0]))
                    return start, max(start, int(raw[1]))
                except (TypeError, ValueError):
                    pass
            return None

        def _holds(meta, detected, idx):
            # `_group_holds_position`
            listed = meta.get("positions")
            if isinstance(listed, list) and idx in listed:
                return True
            bounds = meta.get("position_range")
            if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
                return False
            try:
                lo, hi = int(bounds[0]), int(bounds[1])
            except (TypeError, ValueError):
                return False
            if not lo <= idx <= hi:
                return False
            if isinstance(detected, (list, tuple)) and detected:
                held = set()
                for value in detected:
                    try:
                        held.add(int(value))
                    except (TypeError, ValueError):
                        continue
                return idx in held
            return True

        def _export_range():
            # `_resolve_frame_range_for_position`: the Mark-and-Find group
            # holding the position (a chamber's: its image's, `chamber_source`),
            # else the top-level `frame_range`.
            name = str(pos_dir)
            number = position_number(name)
            entry = (_section("crop_stabilisation").get("positions") or {})
            entry = entry.get(name) if isinstance(entry, dict) else None
            if isinstance(entry, dict) and entry.get("source") not in (None, ""):
                source = str(entry["source"]).strip()
                image, k = divmod((number or 0) - 10000, 100)
                if (number is not None and number >= 10000 and 0 < image <= 99
                        and 0 < k <= 99 and position_number(source) == image
                        and source.startswith("Pos")
                        and position_name(number) == name):
                    number = image
            chosen = _section("positions").get("mark_and_find_groups_selection")
            detected = _section("positions").get("mark_and_find_groups_detected")
            if isinstance(chosen, dict) and number is not None:
                for group_id, meta in chosen.items():
                    if not isinstance(meta, dict):
                        continue
                    found = (
                        detected.get(group_id) if isinstance(detected, dict) else None
                    )
                    if _holds(meta, found, number):
                        result = _frame_range(meta.get("frame_range"))
                        if result is not None:
                            return result
                        break
            return _frame_range(_cfg.get("frame_range"))

        def _declared_window():
            # `declared_cut_window`: the split's declared range within the
            # position's export range, from frame 1; None when undeclared.
            for name, first, last in _declared_splits():
                if _key(name) != _key(split):
                    continue
                first = max(1, first)
                bounds = _export_range()
                if bounds is not None:
                    first, last = max(first, bounds[0]), min(last, bounds[1])
                return first, last
            return None

        # `split_left_uncut`: growth_analysis.selected_splits leaves it out.
        _sel = _section("growth_analysis").get("selected_splits")
        _picked = {
            _key(v) for v in _sel if v is not None and str(v).strip()
        } if isinstance(_sel, (list, tuple)) else set()
        left_out = bool(_picked) and _key(split) not in _picked

        def _left_out_advice(retrack):
            # `left_out_cut_advice`: growth_analysis never cuts a split its
            # selection leaves out, so its stale cut stays stale.
            stages = (
                "tracking, lineage and growth_analysis" if retrack
                else "growth_analysis"
            )
            return (
                "growth_analysis.selected_splits leaves it out, so no stage cuts "
                "it again: `friendchip cleanup --config <config>` lists it and with "
                "--apply removes it, so the split is skipped, or select it in "
                f"growth_analysis.selected_splits and re-run {stages}"
            )

        cuts = root / "splits"
        cut_dir = next(
            (p for p in (sorted(cuts.iterdir()) if cuts.is_dir() else [])
             if p.is_dir() and _key(p.name) == _key(split)),
            None,
        )
        declared = _declared_window()
        retrack = None
        if declared is not None and (
            declared[0] > declared[1] or declared[0] < span[0]
            or declared[1] > span[1]
        ):
            # `window_outside_span`: no cut can hold frames the movie lacks.
            retrack = (
                f"frames {declared[0]}-{declared[1]} lie outside the frames the "
                f"movie was tracked over ({span[0]}-{span[1]}); "
                + (_left_out_advice(True) if left_out and cut_dir is not None
                   else "re-run tracking and lineage")
            )
        # lineage-door-exempt: template copy (cannot import FriendChip)
        movie = root / "track_output_strack.csv"
        if cut_dir is None:
            if not movie.is_file():
                return None, ""
            # A split growth_analysis.selected_splits leaves out is never cut;
            # the stages skip it, named, whatever the reason it has
            # no cut.
            if left_out:
                return None, (
                    "not cut, growth_analysis.selected_splits leaves it out: skipped"
                )
            return None, retrack or "not cut yet: run growth_analysis"
        if retrack is not None:
            return None, retrack
        recut = "; " + (
            _left_out_advice(False) if left_out else "re-run growth_analysis"
        )
        try:
            cut = json.loads((cut_dir / "_split_cut.json").read_text("utf-8"))
        except (OSError, ValueError):
            return None, "no complete cut (no readable _split_cut.json)" + recut
        window = cut.get("window") if isinstance(cut, dict) else None
        if (
            not isinstance(cut, dict) or cut.get("rule") != "P2"
            or not isinstance(window, list) or len(window) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in window)
            or window[0] > window[1]
        ):
            return None, "_split_cut.json is not a rule P2 record of a window" + recut
        recorded = cut.get("source_fingerprint")
        if not isinstance(recorded, str) or not recorded:
            return None, "the cut does not record the movie table it was cut from" + recut
        digest = hashlib.sha256()
        try:
            st = movie.stat()
            mtime = st.st_mtime_ns // 100 * 100
            digest.update(f"{movie.name}|{st.st_size}|{mtime}".encode())
        except OSError:
            digest.update(f"{movie.name}|missing".encode())
        if recorded != "sha256:" + digest.hexdigest():
            return None, (
                f"the movie's {movie.name} is not the one this split was cut from "
                "(lineage re-ran, or the tree was copied without timestamps)" + recut
            )
        if declared is not None and tuple(declared) != tuple(window):
            return None, (
                f"cut to frames {window[0]}-{window[1]}, but the split is declared "
                f"over {declared[0]}-{declared[1]} now" + recut
            )
        return cut_dir, ""

    def stale_fit_reason(lineage_dir, experiment_path=None):
        """Why the fitted table in ``lineage_dir`` is not a fit of the lineage
        table beside it, or "" when it may be read.

        Only growth_analysis rewrites `track_output_strack_updated.csv`, so after
        a re-track it is the earlier tracking's: its ids name other cells of the
        masks. growth_analysis's record of the fit (`_growth_fit_job.json`)
        decides, by name, size and modification time. A fit with no record is
        read, except on a channel tracked over the whole movie, a layout younger
        than the record; so is one on a tree copied without its timestamps, where
        the record matches neither table. A split's cut answers to its own record
        (`lineage_dir_for`). A copy of
        `friendchip.runners._helpers.lineage_outputs.SplitLineage.stale_fit_reason`
        (a template cannot import FriendChip), held to its decision by
        `test_notebook_templates`.

        Said in the words of the stages' refusal (`stale_cut_refusal`):
        the folder, why, and what to re-run; a split folder that
        growth_analysis.selected_splits in the experiment's config leaves out is
        told to select it first, since growth_analysis does not fit it again.
        """
        import hashlib
        import json

        if lineage_dir is None or (
            lineage_dir.parent.name == "splits"
            and lineage_dir.parent.parent.name == "lineage"
        ):
            return ""
        # lineage-door-exempt: template copy (cannot import FriendChip)
        fitted = lineage_dir / "track_output_strack_updated.csv"
        # lineage-door-exempt: template copy (cannot import FriendChip)
        raw = lineage_dir / "track_output_strack.csv"
        if not (fitted.is_file() and raw.is_file()):
            return ""

        def _record(name):
            try:
                value = json.loads((lineage_dir / name).read_text("utf-8"))
            except (OSError, ValueError):
                return None
            return value if isinstance(value, dict) else None

        def _is(recorded, path):
            # `inputs_fingerprint_matches`: either mtime grid, nothing recorded
            # is no contradiction.
            if not recorded:
                return True
            try:
                st = path.stat()
            except OSError:
                return False
            return recorded in {
                "sha256:" + hashlib.sha256(
                    f"{path.name}|{st.st_size}|{st.st_mtime_ns // g * g}".encode()
                ).hexdigest()
                for g in (100, 1)
            }

        manifest = _record("lineage_manifest.json") or {}
        span = manifest.get("span")
        whole_movie = (
            manifest.get("layout") == "whole_movie"
            and isinstance(span, list) and len(span) == 2
            and all(isinstance(v, int) and not isinstance(v, bool) for v in span)
            and span[0] <= span[1]
        )
        record = _record("_growth_fit_job.json")
        if record is None:
            why = (
                "no readable _growth_fit_job.json beside it, on a channel tracked "
                "over the whole movie since"
            ) if whole_movie else ""
        else:
            why = (
                f"{raw.name} is not the table it was fitted from"
            ) if not _is(str(record.get("inputs_fingerprint") or ""), raw) and (
                whole_movie or _is(str(record.get("table_fingerprint") or ""), fitted)
            ) else ""
        if not why:
            return ""
        # `_fit_place`: `PosNN/<Channel>` for a channel's root, with the split
        # folder after it for a split's own.
        folder = lineage_dir.parent
        above = [folder.name, folder.parent.name, folder.parent.parent.name]
        split = None
        label = f"{above[1]}/{above[0]}"
        if above[2].lower().startswith("pos") and position_number(above[2]) is not None:
            split, label = above[0], f"{above[2]}/{above[1]}/{above[0]}"
        # `split_left_uncut`: growth_analysis.selected_splits leaves the folder out.
        left_out = False
        if split is not None and experiment_path is not None:
            try:
                cfg = json.loads(
                    (experiment_path / "friendchip_config.json").read_text("utf-8")
                )
            except (OSError, ValueError):
                cfg = {}
            stage = cfg.get("growth_analysis") if isinstance(cfg, dict) else None
            chosen = stage.get("selected_splits") if isinstance(stage, dict) else None

            def _token(name):
                return re.sub(r"[^0-9a-z+-]+", "", str(name).strip().lower())

            picked = {
                _token(v) for v in chosen if v is not None and str(v).strip()
            } if isinstance(chosen, (list, tuple)) else set()
            left_out = bool(picked) and _token(split) not in picked
        advice = (
            "growth_analysis.selected_splits leaves it out, so growth_analysis "
            "does not fit it again: select it there and re-run growth_analysis"
        ) if left_out else "re-run growth_analysis"
        return (
            "growth table(s) of an earlier lineage run not readable: "
            f"{label}: {why}; {advice}"
        )

    def mask_frame_number(path):
        """Absolute 1-based frame number off a `…_NNN_cp_masks.tif` name.

        The same rule the runners use (`_helpers/scope._frame_number_strict`):
        strip the known mask suffix, then take the trailing integer. -1 when the
        name carries none, so a misnamed file sorts first and misses every join
        rather than silently borrowing a neighbour's frame.
        """
        stem = path.stem
        for suffix in ("_cp_masks", "_cp_outlines", "_binary", "_shadow"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        m = re.search(r"(\d+)$", stem)
        return int(m.group(1)) if m else -1

    def load_cell_growth(lineage_dir, metric_column):
        """`(frame, labelID) -> rate` for one position × channel × split.

        Keyed on the PAIR, never on the label alone. A raw
        `Segmentation_masks/…/*_cp_masks.tif` value is a per-frame *segmentation*
        id; `lineage._relabel_stack_by_track` maps labelID → trackID separately
        per frame before writing `tracking_strack.h5`, so the two are different
        namespaces. Indexing a track-keyed map with a mask label paints a cell
        with another cell's growth rate, and a reused label changes identity
        between frames. Split-specific track ids overlap on top of
        that, which is why the split is part of the directory, not a filter.

        `frame` in the lineage CSV is the ABSOLUTE 1-based number (post-2026-07
        runs; `lineage_manifest.json` marks it), and so is the number in the mask
        filename — so the join needs neither side to guess a range.

        Returns `(map, frames)`; `frames` is every frame the table covers, which
        is how the view knows which masks this split actually explains.
        """
        empty: tuple[dict, set] = ({}, set())
        if lineage_dir is None:
            return empty
        # lineage-door-exempt: template copy (cannot import FriendChip)
        path = lineage_dir / "track_output_strack_updated.csv"
        if not path.exists():
            return empty
        try:
            header = set(pl.read_csv(path, n_rows=0).columns)
            if not {"frame", "labelID", metric_column} <= header:
                return empty
            df = pl.read_csv(path, columns=["frame", "labelID", metric_column])
        except Exception:  # noqa: BLE001 - besteffort
            return empty
        df = df.drop_nulls(["frame", "labelID"])
        if df.is_empty():
            return empty
        frames = {int(f) for f in df["frame"].unique().to_list()}
        rated = df.drop_nulls([metric_column])
        gmap = {
            (int(f), int(lbl)): float(v)
            for f, lbl, v in zip(
                rated["frame"].to_list(),
                rated["labelID"].to_list(),
                rated[metric_column].to_list(),
            )
        }
        return gmap, frames

    return (
        LINEAGE_METRIC_COLUMNS,
        lineage_dir_for,
        load_cell_growth,
        mask_frame_number,
        stale_fit_reason,
    )


# ─── Tab 4 — Spatial / Timepoint Explorer ────────────────────────────────────
# Split across cells (position widget → channel/mode widgets → display) because
# a UIElement's `.value` cannot be read in the same cell that creates it, and
# the channel dropdown's very options depend on the position widget's value.
@app.cell(hide_code=True)
def _(experiment_path, mo):
    _pos_dirs: list[str] = []
    spatial_error: object = None
    if experiment_path is None:
        spatial_error = mo.callout(mo.md("Set experiment path first."), kind="info")
    else:
        _mask_root = experiment_path / "Segmentation_masks"
        if not _mask_root.is_dir():
            spatial_error = mo.callout(
                mo.md(f"Segmentation masks not found at `{_mask_root}`."), kind="warn"
            )
        else:
            _pos_dirs = sorted(
                p.name for p in _mask_root.iterdir()
                if p.is_dir() and p.name.startswith("Pos")
            )
            if not _pos_dirs:
                spatial_error = mo.callout(
                    mo.md("No position directories found in Segmentation_masks."), kind="warn"
                )

    spatial_pos_sel = mo.ui.dropdown(
        options=_pos_dirs, value=_pos_dirs[0] if _pos_dirs else None, label="Position"
    )
    return spatial_error, spatial_pos_sel


@app.cell(hide_code=True)
def _(cell_type_label, colour_preset, experiment_path, mo, spatial_pos_sel):
    _ch_dirs: list[str] = []
    _pos = spatial_pos_sel.value
    if experiment_path is not None and _pos:
        _pos_path = experiment_path / "Segmentation_masks" / _pos
        if _pos_path.is_dir():
            _ch_dirs = sorted(p.name for p in _pos_path.iterdir() if p.is_dir())

    _ch_opts = {cell_type_label(c, colour_preset): c for c in _ch_dirs}
    spatial_ch_sel = mo.ui.dropdown(
        options=_ch_opts, value=next(iter(_ch_opts), None), label="Cell type"
    )
    spatial_mode_sel = mo.ui.radio(
        options=["mask", "growth"], value="mask", label="Colouring mode",
    )
    return spatial_ch_sel, spatial_mode_sel


@app.cell(hide_code=True)
def _(
    LINEAGE_METRIC_COLUMNS,
    experiment_path,
    lineage_dir_for,
    load_cell_growth,
    metric_select,
    spatial_ch_sel,
    spatial_mode_sel,
    spatial_pos_sel,
    split_select,
    stale_fit_reason,
):
    # Loaded HERE, not inside the frame view: the view re-renders on every tick
    # of the play slider and the lineage table runs to ~90 MB, so reading it
    # there would cost a full parse per frame.
    spatial_growth: dict = {}
    spatial_growth_frames: set = set()
    spatial_lineage_dir, spatial_lineage_refusal = lineage_dir_for(
        experiment_path, spatial_pos_sel.value, spatial_ch_sel.value, split_select.value,
    )
    #: Only the two REPORTED trajectories have a per-cell column. The
    #: biomass-weighted and cell-number rates are properties of a position ×
    #: channel × split — a weight across cells, a count of cells — so one cell
    #: has no value of them. Colouring by the positive-only rate instead would be
    #: showing another metric under this one's name: refuse and say so.
    _cell_column = LINEAGE_METRIC_COLUMNS.get(metric_select.value or "growth_rate_all_windows")
    spatial_metric_refusal = (
        "" if _cell_column is not None else
        f"`{metric_select.value}` is a rate of the whole position × channel × "
        "split, not of any one cell, so there is no per-cell value to colour by. "
        "Pick **positive only** or **all windows, signed** as the growth metric "
        "in the sidebar, or switch the colouring mode back to `mask`."
    )
    #: The positive-only view's per-cell column is the closest analogue, not the
    #: same metric, so the page says which one it paints.
    spatial_metric_note = (
        "Cells are coloured by `growth_rate_perHour`: each track's median over "
        "**all** its windows, filed by sign: a track with a negative median is "
        "grey, unless no track here has a non-negative one, when every median "
        "is shown. The sidebar's **positive only** rate is the "
        "mean over positive windows; there is no per-cell column of it."
        if _cell_column == "growth_rate_perHour" else ""
    )
    spatial_fit_refusal = ""
    if spatial_mode_sel.value == "growth" and _cell_column is not None:
        # An earlier tracking's rates would paint this one's cells.
        if not spatial_lineage_refusal:
            spatial_fit_refusal = stale_fit_reason(spatial_lineage_dir, experiment_path)
        if not (spatial_lineage_refusal or spatial_fit_refusal):
            spatial_growth, spatial_growth_frames = load_cell_growth(
                spatial_lineage_dir, _cell_column,
            )
    return (
        spatial_fit_refusal, spatial_growth, spatial_growth_frames,
        spatial_lineage_dir, spatial_lineage_refusal, spatial_metric_note,
        spatial_metric_refusal,
    )


# Split across cells for the same reason Tab 5 below is: a UIElement's `.value`
# cannot be read in the cell that CREATED it. `mo.lazy` does not exempt the rule —
# its callback runs inside a function-call execution context that registers the
# new element against that very cell, so `player.value` raised
# `RuntimeError: Accessing the value of a UIElement in the cell that created it`
# and the Spatial tab failed to open at all whenever masks were present.
# It is also why the player was inert: a widget with no downstream
# cell gives marimo nothing to re-run when the user drags it, so the frame could
# never have advanced even had the read been legal.
#
# The frame set is resolved here (it depends only on the pickers) and the image
# is rendered in the next cell, which is the one that reads the player.
@app.cell(hide_code=True)
def _(
    PlaySlider,
    experiment_path,
    mask_frame_number,
    mo,
    spatial_ch_sel,
    spatial_error,
    spatial_fit_refusal,
    spatial_growth,
    spatial_growth_frames,
    spatial_lineage_dir,
    spatial_lineage_refusal,
    spatial_metric_refusal,
    spatial_missing,
    spatial_mode_sel,
    spatial_pos_sel,
    split_select,
):
    spatial_frames: list = []
    spatial_scope_note = ""
    spatial_player = None
    spatial_notice = None

    if spatial_missing:
        spatial_notice = mo.callout(
            mo.md(f"This tab needs `tifffile`, `pillow` and `wigglystuff` "
                  f"({spatial_missing}). Install them from the prompt "
                  "`marimo edit` shows, or start the notebook with `--sandbox`."),
            kind="danger",
        )
    elif spatial_error is not None:
        spatial_notice = spatial_error
    elif spatial_ch_sel.value is None:
        spatial_notice = mo.callout(mo.md("No channel selected."), kind="warn")
    else:
        _pos = spatial_pos_sel.value
        _ch = spatial_ch_sel.value
        _ch_path = experiment_path / "Segmentation_masks" / _pos / _ch
        try:
            _files = sorted(
                (f for f in _ch_path.iterdir()
                 if f.suffix == ".tif" and "_cp_masks" in f.name),
                key=lambda f: (mask_frame_number(f), f.name),
            )
        except OSError:
            _files = []
        if not _files:
            spatial_notice = mo.callout(
                mo.md(f"No `_cp_masks.tif` files found in `{_ch_path}`."), kind="warn"
            )
        elif spatial_mode_sel.value == "growth" and spatial_metric_refusal:
            spatial_notice = mo.callout(mo.md(spatial_metric_refusal), kind="warn")
        elif spatial_mode_sel.value == "growth" and not spatial_growth:
            # Refuse rather than paint. The lineage table is what turns a
            # per-frame mask label into a growth rate; without it every cell
            # would go grey behind a colour bar that says nothing.
            _where = (
                f"this split's lineage table is not readable: {spatial_lineage_refusal}"
                if spatial_lineage_refusal else spatial_fit_refusal
                if spatial_fit_refusal else
                "expected `track_output_strack_updated.csv` under "
                f"`{spatial_lineage_dir}`. Run `friendchip lineage` "
                "and `friendchip growth_analysis` for this split"
            )
            spatial_notice = mo.callout(
                mo.md(
                    "No per-cell growth rates for "
                    f"`{_pos}/{_ch}` at split **{split_select.value}** — "
                    f"{_where}, or switch the colouring mode back to `mask`."
                ),
                kind="warn",
            )
        else:
            if spatial_mode_sel.value == "growth":
                # The masks span the whole timelapse; the lineage table covers
                # only this split's frames. Show the frames it explains, and say
                # so — a slider that runs off the end of the data looks like the
                # analysis lost cells.
                _in_split = [
                    f for f in _files if mask_frame_number(f) in spatial_growth_frames
                ]
                if _in_split and len(_in_split) != len(_files):
                    spatial_scope_note = (
                        f" · split **{split_select.value}**, "
                        f"frames {mask_frame_number(_in_split[0])}–"
                        f"{mask_frame_number(_in_split[-1])}"
                    )
                    _files = _in_split
            spatial_frames = _files
            # PlaySlider (wigglystuff ≥0.5) uses interval_ms, not fps
            # (3 fps ≈ 333 ms), and defaults max_value to 100 — span it to
            # the frame count so every frame is reachable.
            spatial_player = mo.ui.anywidget(
                PlaySlider(value=0, min_value=0, max_value=len(_files) - 1,
                           step=1, interval_ms=333)
            )
    return spatial_frames, spatial_notice, spatial_player, spatial_scope_note


@app.cell(hide_code=True)
def _(
    Image,
    mask_frame_number,
    mo,
    np,
    spatial_ch_sel,
    spatial_error,
    spatial_frames,
    spatial_growth,
    spatial_metric_note,
    spatial_mode_sel,
    spatial_notice,
    spatial_player,
    spatial_pos_sel,
    spatial_scope_note,
    tifffile,
):
    def _spatial_tab():
        # The pickers stay above any notice: a notice may say to change one (the
        # colouring mode, the cell type), and a tab of the notice alone left
        # nothing to change. Only with no position to pick, which
        # spatial_error says, are there no pickers to show.
        controls = [] if spatial_error is not None else [mo.hstack(
            [spatial_pos_sel, spatial_ch_sel, spatial_mode_sel], align="start",
        )]
        if spatial_notice is not None:
            return mo.vstack([*controls, spatial_notice])
        if spatial_player is None or not spatial_frames:
            return mo.vstack(
                [*controls, mo.callout(mo.md("No frames to show."), kind="warn")]
            )

        def _frame_view():
            import io

            pos = spatial_pos_sel.value
            ch = spatial_ch_sel.value
            mask_files = spatial_frames
            scope_note = spatial_scope_note
            player = spatial_player
            growth_mode = spatial_mode_sel.value == "growth"

            n_frames = len(mask_files)
            # `mo.ui.anywidget(...).value` is a dict of traits, so read the
            # current frame from value["value"] — in THIS cell, not the one that
            # made the widget.
            raw_frame = player.value.get("value", 0) if isinstance(player.value, dict) else 0
            frame_idx = min(int(raw_frame or 0), n_frames - 1)
            mask_file = mask_files[frame_idx]
            frame_number = mask_frame_number(mask_file)
            mask_img = tifffile.imread(mask_file).astype(np.int32)

            if growth_mode:
                # The join, keyed on (absolute frame, mask label) — see
                # `load_cell_growth`. Anything else, including the label alone,
                # is a different id namespace.
                def _rate_for(lbl: int):
                    return spatial_growth.get((frame_number, int(lbl)))

                vals = [
                    v if (v := _rate_for(lbl)) is not None else float("nan")
                    for lbl in np.unique(mask_img) if lbl != 0
                ]
                valid_vals = [v for v in vals if np.isfinite(v)]
                vmin = float(np.percentile(valid_vals, 5)) if valid_vals else 0.0
                vmax = float(np.percentile(valid_vals, 95)) if valid_vals else 1.0

                def _rdylgn(t: float) -> tuple[int, int, int]:
                    t = max(0.0, min(1.0, t))
                    if t < 0.5:
                        r = int(255 * (0.647 + t * 2 * (1.0 - 0.647)))
                        g = int(255 * t * 2 * 0.867)
                        b = int(255 * t * 2 * 0.024)
                    else:
                        s = (t - 0.5) * 2
                        r = int(255 * (1.0 - s) * 1.0)
                        g = int(255 * (0.867 + s * (0.549 - 0.867)))
                        b = int(255 * s * 0.235)
                    return (r, g, b)

                span = vmax - vmin if vmax != vmin else 1.0
                rgb = np.zeros((*mask_img.shape, 3), dtype=np.uint8)
                for lbl in np.unique(mask_img):
                    if lbl == 0:
                        continue
                    gr = _rate_for(lbl)
                    if gr is None or not np.isfinite(gr):
                        colour: tuple[int, int, int] = (180, 180, 180)
                    else:
                        colour = _rdylgn((float(gr) - vmin) / span)
                    rgb[mask_img == lbl] = colour
                pil_img = Image.fromarray(rgb)
            else:
                _TAB20 = [
                    (31,119,180),(255,127,14),(44,160,44),(214,39,40),(148,103,189),
                    (140,86,75),(227,119,194),(127,127,127),(188,189,34),(23,190,207),
                    (174,199,232),(255,187,120),(152,223,138),(255,152,150),(197,176,213),
                    (196,156,148),(247,182,210),(199,199,199),(219,219,141),(158,218,229),
                ]
                labels = np.unique(mask_img)
                rgb = np.zeros((*mask_img.shape, 3), dtype=np.uint8)
                for lbl in labels:
                    if lbl == 0:
                        continue
                    rgb[mask_img == lbl] = _TAB20[int(lbl) % 20]
                pil_img = Image.fromarray(rgb)

            buf = io.BytesIO()
            pil_img.save(buf, format="PNG")
            buf.seek(0)
            # The ABSOLUTE frame number, not the slider index: it is what the
            # mask filename, the lineage table and every other view name, and on
            # a split that does not start at 1 the two differ.
            return mo.vstack([
                mo.hstack([
                    player,
                    mo.md(f"Frame **{frame_number}** ({frame_idx + 1} / {n_frames}){scope_note}"),
                ]),
                *([mo.md(spatial_metric_note)]
                  if growth_mode and spatial_metric_note else []),
                mo.image(buf.read(), alt=f"{pos} {ch} frame {frame_number}"),
            ])

        return mo.vstack([*controls, _frame_view()])

    tab4_content = _spatial_tab()
    return (tab4_content,)


# ─── Tab 5 — Individual Track Explorer ───────────────────────────────────────
# Split across cells (widgets → CSV load → track-id widget → display) because a
# UIElement's `.value` cannot be read in the same cell that creates it — reading
# it there both raises RuntimeError at runtime and means the widget is inert
# (there is no downstream cell for marimo to re-run when the user changes it).
@app.cell(hide_code=True)
def _(cell_type_label, colour_preset, growth_df, mo, position_name):
    _available_channels = (
        sorted(growth_df["channel"].drop_nulls().unique().to_list())
        if "channel" in growth_df.columns else []
    )
    _track_opts = {cell_type_label(c, colour_preset): c for c in _available_channels}
    track_ch_sel = mo.ui.dropdown(
        options=_track_opts,
        value=next(iter(_track_opts), None),
        label="Cell type",
    )
    _pos_options = (
        sorted(growth_df["position"].drop_nulls().unique().to_list())
        if "position" in growth_df.columns else []
    )
    # Shown by name (a chamber's 10402 is `Pos04-02`); the value is the number.
    track_pos_sel = mo.ui.dropdown(
        options={position_name(p): p for p in _pos_options},
        value=position_name(_pos_options[0]) if _pos_options else None,
        label="Position",
    )
    track_overlay_toggle = mo.ui.switch(label="Overlay all tracks (faint)", value=False)
    return track_ch_sel, track_overlay_toggle, track_pos_sel


@app.cell(hide_code=True)
def _(
    experiment_path,
    lineage_dir_for,
    pl,
    split_select,
    stale_fit_reason,
    track_ch_sel,
    track_pos_sel,
):
    track_csv: pl.DataFrame = pl.DataFrame()
    # One door for "which lineage directory" — the Spatial tab reads it too, and
    # two spellings of the split match is how they would come to disagree.
    _lineage_dir, track_lineage_refusal = lineage_dir_for(
        experiment_path, track_pos_sel.value, track_ch_sel.value, split_select.value,
    )
    # A fitted table of an earlier tracking is passed over for the lineage table
    # beside it, and the tab says so.
    track_stale_fit = stale_fit_reason(_lineage_dir, experiment_path)
    if _lineage_dir is not None:
        # lineage-door-exempt: template copy (cannot import FriendChip)
        for _name in ("track_output_strack_updated.csv", "track_output_strack.csv")[
            1 if track_stale_fit else 0:
        ]:
            _p = _lineage_dir / _name
            if _p.exists():
                try:
                    # Read as text: ``40`` then ``40;41`` would fail a guessed
                    # number column, and this table would come up empty.
                    track_csv = pl.read_csv(
                        _p, schema_overrides={"shared_disturbance_frames": pl.String}
                    )
                except Exception:  # noqa: BLE001 - besteffort
                    pass
                break
    return track_csv, track_lineage_refusal, track_stale_fit


@app.cell(hide_code=True)
def _(mo, track_csv):
    # The lineage CSV names it `trackID` (MIDAP/STRACK spelling). `track_id` was
    # never a column any FriendChip run wrote — the tab looked right only because
    # it never got as far as reading one: it built a `<Channel>/lineage` path
    # that a split experiment does not have, so the missing-CSV callout fired
    # first and hid this. Resolve it the same way `area_col` is resolved.
    _track_id_col = next(
        (c for c in ("trackID", "track_id", "TrackID") if c in track_csv.columns),
        "trackID",
    )
    track_options: list[int] = []
    if not track_csv.is_empty() and _track_id_col in track_csv.columns:
        track_options = sorted(
            int(t) for t in track_csv[_track_id_col].drop_nulls().unique().to_list()
        )

    track_id_input = mo.ui.number(
        start=min(track_options) if track_options else 0,
        stop=max(track_options) if track_options else 0,
        step=1,
        value=track_options[0] if track_options else 0,
        label="Track ID",
    )
    track_id_col = _track_id_col
    return track_id_col, track_id_input, track_options


@app.cell(hide_code=True)
def _(
    alt,
    experiment_path,
    figure,
    figure_name,
    growth_df,
    mo,
    np,
    pl,
    position_name,
    track_ch_sel,
    track_csv,
    track_font,
    track_id_col,
    track_id_input,
    track_lineage_refusal,
    track_options,
    track_overlay_toggle,
    track_pos_sel,
    track_stale_fit,
):
    def _track_tab():
        if experiment_path is None or growth_df.is_empty():
            return mo.callout(mo.md("Growth data not available."), kind="info")

        frame_col = "frame"
        area_col = next(
            (c for c in ("area", "Area", "cell_area") if c in track_csv.columns), None
        )

        track_id = int(track_id_input.value) if track_options else None

        if track_csv.is_empty() or area_col is None or frame_col not in track_csv.columns:
            plot_section: object = mo.callout(
                mo.md(
                    f"This split's lineage table is not readable: {track_lineage_refusal}."
                    if track_lineage_refusal else
                    "Lineage CSV not found or missing frame/area columns. "
                    "Run `friendchip lineage` to generate it."
                ),
                kind="warn",
            )
        else:
            track_data = (
                track_csv.filter(pl.col(track_id_col) == track_id)
                .sort(frame_col)
                .with_columns(
                    (pl.col(area_col).clip(lower_bound=1e-6).log(base=2)).alias("log2_area")
                )
            )

            area_layers: list = []
            log2_layers: list = []

            if track_overlay_toggle.value:
                overlay_df = (
                    track_csv.filter(pl.col(track_id_col).is_in(track_options[:40]))
                    .sort(frame_col)
                    .with_columns(
                        (pl.col(area_col).clip(lower_bound=1e-6).log(base=2)).alias("log2_area")
                    )
                )
                area_layers.append(
                    alt.Chart(overlay_df).mark_line(
                        color="#aaaaaa", opacity=0.3, strokeWidth=0.7
                    ).encode(
                        x=alt.X(f"{frame_col}:Q"),
                        y=alt.Y(f"{area_col}:Q", title="Area (pixels)"),
                        detail=f"{track_id_col}:N",
                    )
                )
                log2_layers.append(
                    alt.Chart(overlay_df).mark_line(
                        color="#aaaaaa", opacity=0.3, strokeWidth=0.7
                    ).encode(
                        x=alt.X(f"{frame_col}:Q"),
                        y=alt.Y("log2_area:Q", title="log₂(Area)"),
                        detail=f"{track_id_col}:N",
                    )
                )

            area_layers.append(
                alt.Chart(track_data).mark_line(
                    color="#1a73e8", strokeWidth=2.2, point=True
                ).encode(
                    x=alt.X(f"{frame_col}:Q", title="Frame"),
                    y=alt.Y(f"{area_col}:Q", title="Area (pixels)"),
                    tooltip=[frame_col, area_col],
                )
            )

            selected_log2 = alt.Chart(track_data).mark_line(
                color="#1a73e8", strokeWidth=2.2, point=True
            ).encode(
                x=alt.X(f"{frame_col}:Q", title="Frame"),
                y=alt.Y("log2_area:Q", title="log₂(Area)"),
                tooltip=[frame_col, "log2_area"],
            )
            log2_layers.append(selected_log2)

            ols_title = "log₂(area) — slope = growth rate proxy"
            if len(track_data) > 2:
                x_arr = track_data[frame_col].to_numpy().astype(float)
                y_arr = track_data["log2_area"].to_numpy().astype(float)
                valid_mask = np.isfinite(y_arr)
                if valid_mask.sum() > 2:
                    coeffs = np.polyfit(x_arr[valid_mask], y_arr[valid_mask], 1)
                    x_fit = np.linspace(x_arr.min(), x_arr.max(), 100)
                    fit_pl = pl.DataFrame({
                        "frame_fit": x_fit,
                        "log2_area_fit": np.polyval(coeffs, x_fit),
                    })
                    log2_layers.append(
                        alt.Chart(fit_pl).mark_line(
                            color="#e8341a", strokeDash=[5, 3], strokeWidth=1.8
                        ).encode(
                            x="frame_fit:Q",
                            y="log2_area_fit:Q",
                        )
                    )
                    ols_title = f"log₂(area) — slope={coeffs[0]:.4f}"

            area_chart = alt.layer(*area_layers).properties(
                title="Cell area over time", width=440, height=300
            )
            log2_chart = alt.layer(*log2_layers).properties(
                title=ols_title, width=440, height=300
            )
            plot_section = figure(
                alt.hconcat(area_chart, log2_chart),
                figure_name("track", position_name(track_pos_sel.value),
                            track_ch_sel.value, track_id),
                track_font,
            )

        # No per-track rate table here: growth_data.csv holds one row per
        # position x channel x split and no track id, so a summary keyed on the
        # track was always blank. The curve above is the track; its
        # per-window rates are in the lineage CSV it is drawn from.

        # The stages' words name files bare (`_growth_fit_job.json`), whose
        # underscores would end the italics: escaped, they stay text.
        stale_said = track_stale_fit.replace("_", "\\_")
        return mo.vstack([
            mo.hstack(
                [track_ch_sel, track_pos_sel, track_id_input,
                 track_overlay_toggle],
                align="start",
            ),
            plot_section,
            mo.md(
                f"_{stale_said}. The track is drawn from the lineage table, "
                "before the jump gate._" if track_stale_fit else ""
            ),
        ])

    tab5_content = _track_tab()
    return (tab5_content,)


# ─── Tab 6 — Statistics ───────────────────────────────────────────────────────
@app.cell(hide_code=True)
def _(mo, significance):
    #: RAW or the level-0-normalised re-run — two different quantities the
    #: runner writes side by side (`significance/<split>/` and
    #: `significance/<split>/normalized/`). A selector, because pooling them is
    #: how the normalised tables of two sequential media became one fictitious
    #: split. Only offered when both are on disk.
    #:
    #: Its OWN cell: a UI element's `.value` may not be read in the cell that
    #: created it, and marimo raises at RUNTIME for that — `marimo check
    #: --strict` passes over it, which is why a template is verified by being
    #: rendered.
    _variants = sorted({
        str(v)
        for df in significance.values()
        if df is not None and not df.is_empty() and "variant" in df.columns
        for v in df["variant"].drop_nulls().unique().to_list()
    })
    sig_variant_select = mo.ui.dropdown(
        options={"raw (absolute rates)": "raw",
                 "normalised to level 0": "normalised"},
        value="raw (absolute rates)", label="Variant",
    ) if len(_variants) > 1 else None
    sig_variant_fallback = _variants[0] if _variants else "raw"
    return sig_variant_fallback, sig_variant_select


@app.cell(hide_code=True)
def _(
    AXIS_NUMERIC, CHANNEL_COLORS, alt, cell_group_hexes, cell_type_label,
    channel_hex, dunnett_channels, dunnett_fonts, dunnett_identity,
    experiment_cell_groups, figure,
    figure_name, font_px, for_split, growth_df, growth_gated, level_x,
    metric_select, mo, position_number,
    pl, cell_type_legend, colour_preset, sig_variant_fallback, sig_variant_select,
    significance,
    split_note,
    split_select,
    stats_font,
):
    #: Where a mixed plate's group finds its fluorophore and cell type: the
    #: growth table's channels and the preset table's (the identity door's).
    _page_channels = sorted(
        ({str(c) for c in growth_df["channel"].drop_nulls().unique().to_list()}
        if "channel" in growth_df.columns else set())
        | ({str(c) for c in CHANNEL_COLORS.get(colour_preset, {})}
           if isinstance(colour_preset, str) else set())
    )

    #: The tables are keyed by the runner's metric TOKEN, not its column.
    #: `growth_significance` tests the per-window rates only — a biomass weight
    #: does not map onto window samples, and the cell-number rate is one number
    #: per position — so the other sidebar metrics have NO token here, and the
    #: tab says so rather than falling back to the positive-only tables.
    _METRIC_TOKEN = {"growth_rate": "positive_only",
                     "growth_rate_all_windows": "all_windows"}
    _token = _METRIC_TOKEN.get(metric_select.value or "growth_rate_all_windows")
    _variant = (
        sig_variant_select.value if sig_variant_select is not None
        else sig_variant_fallback
    )

    def _pick(key, variant=None):
        """One split, one metric, one variant — the tables carry all three."""
        df = significance.get(key)
        if df is None or df.is_empty():
            return df
        df = for_split(df)
        if "metric" in df.columns:
            df = df.filter(pl.col("metric") == _token)
        if "variant" in df.columns:
            df = df.filter(pl.col("variant") == (variant or _variant))
        return df

    #: The growth_data.csv column each metric token tests.
    _METRIC_COLUMN = {"positive_only": "growth_rate",
                      "all_windows": "growth_rate_all_windows"}

    def _stars(p):
        if p is None:
            return ""
        return ("***" if p < 0.001 else "**" if p < 0.01
                else "*" if p < 0.05 else "ns")

    def _dunnett_section():
        """Each dose against level 0, per channel: the runner's Dunnett verdict
        over the chambers it tested.

        The RAW table, whatever the variant: the normalised re-run divides every
        value by one level-0 mean, so its Dunnett p are the raw ones. The boxes
        are the split's chambers after the sparse, coupled and declared gates —
        the rows `growth_significance` read — never re-tested here.
        """
        head = mo.md("### Dunnett: each dose against level 0")
        if not AXIS_NUMERIC:
            return [head, mo.md(
                "_No Dunnett: no drug-free reference on a categorical axis._")]
        table = _pick("dunnett_results", "raw")
        if table is None or table.is_empty():
            return [head, mo.md(
                "_No Dunnett table for this split and metric — re-run "
                "`friendchip growth_significance` to get Dunnett._")]
        out = [head, mo.md(
            "_Boxes: one value per chamber (the gated rows the runner tested); "
            "above each dose, the runner's family-wise adjusted p against level 0 "
            "(red = rejected at its alpha). Within one experiment dose is "
            "assigned by position block, so this is descriptive._"
        )]
        column = _METRIC_COLUMN[_token]
        rows = for_split(growth_gated)
        if rows is not None and {"channel", "position"} <= set(rows.columns):
            rows = experiment_cell_groups(rows, dunnett_identity, position_number)
        for i, ch in enumerate(dunnett_channels):
            _t = table.filter(pl.col("channel") == ch)
            if (_t.is_empty() or rows is None or column not in rows.columns
                    or "cell_group" not in rows.columns):
                continue
            _v = (
                rows.filter(
                    (pl.col("cell_group") == ch)
                    & pl.col("level").is_not_null() & pl.col(column).is_not_null()
                )
                .select(pl.col("level").cast(pl.Float64),
                        pl.col(column).cast(pl.Float64).alias("value"))
            )
            if _v.is_empty():
                continue
            _p = _t.select(
                pl.col("level").cast(pl.Float64),
                pl.col("p_adj").cast(pl.Float64),
                pl.col("reject").cast(pl.String).str.to_lowercase() == "true",
            )
            _lab = (
                _v.group_by("level").agg(pl.col("value").max().alias("top"))
                .join(_p, on="level", how="left")
                .with_columns(
                    pl.struct(["level", "p_adj"]).map_elements(
                        lambda r: "reference" if r["level"] == 0 else (
                            f"{_stars(r['p_adj'])} p={r['p_adj']:.2g}"
                            if r["p_adj"] is not None else ""),
                        return_dtype=pl.String,
                    ).alias("label"),
                    pl.col("reject").fill_null(False),
                )
            )
            # A mixed plate's group in its cell type's colour, as every chart.
            colour = alt.value(cell_group_hexes(
                [ch], colour_preset, channel_hex, cell_type_label, _page_channels)[0])
            font = dunnett_fonts[i]
            chart = alt.layer(
                alt.Chart(_v).mark_boxplot(size=18, orient="vertical", opacity=0.6)
                .encode(x=level_x(), y=alt.Y("value:Q", title=f"{column} (h⁻¹)",
                                              scale=alt.Scale(zero=False)),
                        color=colour),
                alt.Chart(_v).mark_point(filled=True, size=30, opacity=0.8)
                .encode(x=level_x(), y="value:Q", color=colour),
                alt.Chart(_lab).mark_text(dy=-12, fontSize=font_px(11, font))
                .encode(
                    x=level_x(), y="top:Q", text="label:N",
                    color=alt.condition(alt.datum.reject, alt.value("#c0392b"),
                                        alt.value("gray")),
                ),
            ).properties(
                title=(f"{cell_type_label(ch, colour_preset)}: each dose against "
                       "level 0 (Dunnett)"),
                width=500, height=300,
            )
            out.append(figure(
                chart, figure_name("dunnett", ch, _token, scoped=True), font))
        out.append(mo.ui.table(table, selection=None))
        return out

    def _stats_tab():
        if _token is None:
            return mo.callout(
                mo.md(
                    f"`growth_significance` has no tables for `{metric_select.value}`: "
                    "it tests the per-window rates only (**positive only** and "
                    "**all windows, signed**). Pick one of those as the growth "
                    "metric in the sidebar."
                ),
                kind="info",
            )
        if not significance:
            return mo.callout(
                mo.md(
                    "Significance results not found. "
                    "Run `friendchip growth_significance` to generate them."
                ),
                kind="info",
            )

        sections: list[object] = [
            mo.md(f"*Split `{split_select.value}` · metric `{_token}` · "
                  f"variant `{_variant}` — split and metric are chosen in the "
                  "sidebar.*"),
        ]
        if sig_variant_select is not None:
            sections.append(sig_variant_select)
        # Everything above is the scope header; anything appended past this
        # point is actual content.
        _header_len = len(sections)
        anova = _pick("growth_anova_results")
        if anova is not None and not anova.is_empty():
            sections.append(mo.md("### ANOVA"))
            sections.append(mo.ui.table(anova, selection=None))

        summary = _pick("growth_significance_summary")
        if summary is not None and not summary.is_empty():
            sections.append(mo.md("### Group summary (n, mean, SD, SEM)"))
            sections.append(mo.ui.table(summary, selection=None))

        tukey = _pick("tukey_hsd_results")
        if tukey is not None and not tukey.is_empty():
            sections.append(mo.md("### Tukey HSD pairwise results"))
            p_col = next(
                (c for c in ("p-adj", "p_value") if c in tukey.columns), None
            )
            if p_col:
                # An all-empty p column (one chamber per level) reads as String.
                tukey = tukey.with_columns(
                    (pl.col(p_col).cast(pl.Float64, strict=False) < 0.05)
                    .alias("significant")
                )
            sections.append(mo.ui.table(tukey, selection=None))

        eta2 = _pick("growth_effect_sizes_eta2")
        if eta2 is not None and not eta2.is_empty():
            sections.append(mo.md("### Effect sizes (η², ω², Cohen's f)"))
            sections.append(mo.ui.table(eta2, selection=None))
        kruskal = _pick("kruskal_results")
        if kruskal is not None and not kruskal.is_empty():
            sections.append(mo.md("### Kruskal–Wallis (non-parametric cross-check)"))
            sections.append(mo.ui.table(kruskal, selection=None))
        dunn = _pick("dunn_results")
        if dunn is not None and not dunn.is_empty():
            sections.append(mo.md("### Dunn pairwise (Bonferroni)"))
            sections.append(mo.ui.table(dunn, selection=None))
        if _header_len < len(sections):
            sections.extend(_dunnett_section())

        if summary is not None and not summary.is_empty():
            # `level` is whatever the summary's grouping column was called on
            # disk; `with_level` renamed it at load. Sniffing for "cm" in a
            # column name is exactly what stopped working once the axis could be
            # a medium or a strain pairing.
            level_col = "level" if "level" in summary.columns else None
            ch_col = next((c for c in summary.columns if "channel" in c.lower()), None)
            mean_col = "mean" if "mean" in summary.columns else None
            sem_col = "sem" if "sem" in summary.columns else None

            if level_col and ch_col and mean_col and sem_col:
                sum_plot = summary.with_columns([
                    (pl.col(mean_col) - pl.col(sem_col).fill_null(0)).alias("ymin"),
                    (pl.col(mean_col) + pl.col(sem_col).fill_null(0)).alias("ymax"),
                ])
                # Same palette and cell-type legend as every sibling tab: a cell
                # type must not change colour between one chart and the next.
                scheme = colour_preset
                channels = sorted(summary[ch_col].drop_nulls().unique().to_list())
                # A mixed plate's `<channel>-<CellType>` group in its cell
                # type's colour (`cell_group_hexes`), never its fluorophore's.
                scale = alt.Scale(
                    domain=channels,
                    range=cell_group_hexes(channels, scheme, channel_hex,
                                           cell_type_label, _page_channels),
                )
                colour = alt.Color(
                    f"{ch_col}:N", scale=scale,
                    # Names a mixed plate's group by its cell type too.
                    legend=cell_type_legend(colour_preset, channels=channels),
                )
                line = alt.Chart(sum_plot).mark_line(point=True).encode(
                    x=level_x(),
                    y=alt.Y(f"{mean_col}:Q", title="Mean growth rate ± SEM"),
                    color=colour,
                )
                error_bars = alt.Chart(sum_plot).mark_rule().encode(
                    x=level_x(),
                    y="ymin:Q",
                    y2="ymax:Q",
                    color=alt.Color(f"{ch_col}:N", scale=scale, legend=None),
                )
                stats_chart = (line + error_bars).properties(
                    title="Per-group summary", width=500, height=300
                )
                sections.extend([
                    mo.md("### Summary plot"),
                    figure(
                        stats_chart,
                        figure_name("significance_summary", _token, _variant,
                                    scoped=True),
                        stats_font,
                    ),
                ])

        if len(sections) > _header_len:
            return mo.vstack(sections)
        # Nothing for THIS combination is not "nothing in the directory" — the
        # old message named the directory and was a true-looking sentence about
        # a stage that had run. Splits and metrics are stocked independently (a
        # partial or legacy tree can hold split A only for positive_only and
        # split B only for all_windows), so the recovery a reader needs is the
        # list of combinations that DO have tables; the controls themselves live
        # in the sidebar and never go away.
        _have = sorted({
            (str(r["split"] or "(unsplit)"), str(r["metric"]),
             str(r.get("variant") or "raw"))
            for df in significance.values()
            if df is not None and not df.is_empty()
            and {"split", "metric"} <= set(df.columns)
            for r in df.select(
                [c for c in ("split", "metric", "variant") if c in df.columns]
            ).unique().iter_rows(named=True)
        })
        _note = split_note(*significance.values(), what="significance table")
        if _note is not None:
            sections.append(_note)
        sections.append(mo.callout(
            mo.md(
                f"No significance tables for split `{split_select.value}` · "
                f"metric `{_token}` · variant `{_variant}`.\n\n"
                + ("Available (split · metric · variant):\n\n"
                   + "\n".join(f"- `{s}` · `{m}` · `{v}`" for s, m, v in _have)
                   if _have else
                   "No table in the significance directory names a split and a "
                   "metric — re-run `friendchip growth_significance`.")
            ),
            kind="warn",
        ))
        return mo.vstack(sections)

    tab6_content = _stats_tab()
    return (tab6_content,)


# ─── Tab 7 — Radius Correlation ───────────────────────────────────────────────
@app.cell(hide_code=True)
def _(analysis_subdir, glob_through_splits, pl, read_level_csv, with_level):
    def radius_output_prefix(config) -> str:
        """The base name `growth_radius_analysis` gave its tables.

        A copy of the runner's own read (`_build_settings`: the
        ``growth_radius_analysis.output_prefix`` key, else the default), so an
        experiment run under another prefix fills the Radius Correlation tab
        instead of leaving it empty. Read from the experiment's config, the one
        the run wrote beside its data.
        """
        section = (config or {}).get("growth_radius_analysis") or {}
        return str(section.get("output_prefix", "partner_fraction_radius"))

    def load_radius_runs(
        experiment_path, axis, prefix
    ) -> pl.DataFrame:
        """Every correlation sweep, tagged with its ``split`` and the sweep
        configuration (``config_label``).

        The sweep lives in ``radius_analysis/[<split>/]`` — discovered by
        CONTENT (where the ``{prefix}_correlations*.csv`` actually is) so the
        same walk reads the unsplit tree, the per-split tree, and the
        pre-restructure per-sweep ``*{prefix}*`` dirs. A child folder of
        ``radius_analysis/`` is a SPLIT (the stage's one split layout), never a
        configuration of its own: read as one, every split's sweep was drawn
        under any sidebar split. The flat sweep at the root, and
        the per-sweep dirs (from before splits), are the unsplit run's (split
        ""), which `for_split` shows under ``(unsplit)`` only.
        """
        if experiment_path is None:
            return pl.DataFrame()
        analysis_root = experiment_path / "Growth_rates_analysis"
        if not analysis_root.is_dir():
            return pl.DataFrame()
        radius_root = analysis_subdir(experiment_path, "radius_analysis")
        # Anchored at the prefix: every name the stage writes or wrote starts
        # with it (the scope and split tokens follow), and a leading ``*`` also
        # read another prefix's table ending in this one.
        csvs = glob_through_splits(radius_root, f"{prefix}_correlations*.csv")
        if not csvs:
            csvs = sorted(
                c
                for d in analysis_root.iterdir() if d.is_dir() and prefix in d.name
                for c in sorted(d.glob(f"{prefix}_correlations*.csv"))
            )
        frames = []
        for csv in csvs:
            try:
                df = read_level_csv(csv, axis)
            except Exception:  # noqa: BLE001 - besteffort
                continue
            d = csv.parent
            rel = d.relative_to(radius_root).parts if d.is_relative_to(radius_root) else None
            if rel is None:
                # A pre-restructure per-sweep dir, named by its parameters.
                split = ""
                raw_label = d.name.replace(prefix, "").strip("_") or "default"
            else:
                split = rel[0] if rel else ""
                raw_label = (
                    rel[-1].replace(prefix, "").strip("_") or "default"
                    if len(rel) > 1 else "default"
                )
            df = with_level(df, axis).with_columns(
                pl.lit(split).alias("split"),
                pl.lit(raw_label).alias("config_label"),
            )
            frames.append(df)
        if not frames:
            return pl.DataFrame()
        return pl.concat(frames, how="diagonal_relaxed")

    return load_radius_runs, radius_output_prefix


@app.cell(hide_code=True)
def _(analysis_subdir, glob_through_splits, pl, read_level_csv, with_level):
    def load_partner_fraction_bins(
        experiment_path, axis, prefix
    ) -> pl.DataFrame:
        """Growth per FIXED partner-fraction bin, per condition — the readable
        form of the per-cell raw table (gigabytes per split, never opened here).

        `growth_radius_analysis` writes it into `distance/<condition>/` since
        2026-09-15; an experiment analysed before then has none, and the tab says
        so rather than drawing nothing. Tagged with the split (the directory
        between `radius_analysis/` and `distance/`, "" when flat) and the
        condition (the file's own directory).
        """
        if experiment_path is None:
            return pl.DataFrame()
        radius_root = analysis_subdir(experiment_path, "radius_analysis")
        if not radius_root.is_dir():
            return pl.DataFrame()
        frames = []
        for csv in glob_through_splits(
            radius_root, f"distance/*/{prefix}_partner_fraction_bins*.csv"
        ):
            try:
                df = read_level_csv(csv, axis, infer_schema_length=None)
            except Exception:  # noqa: BLE001 - besteffort
                continue
            cond_dir = csv.parent
            split_dir = cond_dir.parent.parent
            split = "" if split_dir == radius_root else split_dir.name
            frames.append(
                with_level(df, axis).with_columns(
                    pl.lit(split).alias("split"),
                    pl.lit(cond_dir.name).alias("distance_condition"),
                )
            )
        if not frames:
            return pl.DataFrame()
        return pl.concat(frames, how="diagonal_relaxed")

    return (load_partner_fraction_bins,)


@app.cell(hide_code=True)
def _(analysis_subdir, pl, read_tables, with_level):
    def load_length_cross_check(experiment_path, axis) -> pl.DataFrame:
        """`interaction_model`'s ℓ_s against A1's peak radius, per group."""
        if experiment_path is None:
            return pl.DataFrame()
        df = read_tables(
            analysis_subdir(experiment_path, "interaction_model"),
            "interaction_model_length_cross_check.csv", axis,
        )
        return df if df.is_empty() else with_level(df, axis)

    return (load_length_cross_check,)


@app.cell(hide_code=True)
def _(
    axis,
    config,
    experiment_path,
    for_split,
    load_length_cross_check,
    load_partner_fraction_bins,
    load_radius_runs,
    radius_output_prefix,
    split_note,
):
    # Per split, like every growth view: `read_tables` tags each copy. The
    # tables are named by the run's `output_prefix`, never a literal.
    _prefix = radius_output_prefix(config)
    _cross = load_length_cross_check(experiment_path, axis)
    _bins = load_partner_fraction_bins(experiment_path, axis, _prefix)
    _sweep = load_radius_runs(experiment_path, axis, _prefix)
    radius_corr_df = for_split(_sweep)
    length_cross_check_df = for_split(_cross)
    partner_bins_df = for_split(_bins)
    #: Why a table is empty under this split (`split_note`), for its section.
    radius_split_notes = {
        "sweep": split_note(_sweep, what="radius correlation sweep"),
        "cross": split_note(_cross, what="length cross-check table"),
        "bins": split_note(_bins, what="partner-fraction table"),
    }
    return (
        length_cross_check_df, partner_bins_df, radius_corr_df, radius_split_notes,
    )


@app.cell(hide_code=True)
def _(cell_type_label, colour_preset, mo, radius_corr_df):
    _config_labels = (
        sorted(radius_corr_df["config_label"].drop_nulls().unique().to_list())
        if "config_label" in radius_corr_df.columns else []
    )
    _channels = (
        sorted(radius_corr_df["channel"].drop_nulls().unique().to_list())
        if "channel" in radius_corr_df.columns else []
    )
    radius_config_sel = mo.ui.multiselect(
        options=_config_labels, value=_config_labels, label="Configurations"
    )
    _radius_opts = {cell_type_label(c, colour_preset): c for c in _channels}
    radius_channel_sel = mo.ui.radio(
        options=_radius_opts, value=next(iter(_radius_opts), None), label="Cell type"
    )
    radius_corr_sel = mo.ui.radio(
        options=["Spearman", "Pearson"], value="Spearman", label="Correlation"
    )
    # The ANNULUS profile is the one A1 reads its peak radius off: each ring
    # counted once, not the nested discs of the neighbourhood profile.
    radius_profile_sel = mo.ui.radio(
        options=["Neighbourhood (≤ r)", "Annulus (A1 profile)"],
        value="Neighbourhood (≤ r)",
        label="Profile",
    )
    # The baseline is the SMALLEST swept radius, not a dose level — the label
    # said "Cm=0", which named a quantity this toggle never touched.
    radius_normalise_toggle = mo.ui.switch(
        label="Normalise to smallest radius", value=False
    )
    return (
        radius_channel_sel,
        radius_config_sel,
        radius_corr_sel,
        radius_normalise_toggle,
        radius_profile_sel,
    )


@app.cell(hide_code=True)
def _(mo, partner_bins_df):
    _conds = (
        sorted(partner_bins_df["distance_condition"].drop_nulls().unique().to_list())
        if "distance_condition" in partner_bins_df.columns else []
    )
    partner_cond_sel = mo.ui.dropdown(
        options=_conds,
        value="auto" if "auto" in _conds else (_conds[0] if _conds else None),
        label="Distance condition",
    )
    # The extreme bins hold a handful of cell-frames per chamber and their means
    # are noise on the same line as bins holding thousands.
    partner_min_n = mo.ui.number(
        start=1, stop=10000, step=1, value=20, label="Min cells per bin"
    )
    return partner_cond_sel, partner_min_n


@app.cell(hide_code=True)
def _(
    AXIS_SHORT, T975, alt, cell_type_header, colour_preset, figure, figure_name,
    format_level, mo, partner_bins_df, partner_cond_sel, partner_font,
    partner_min_n, pl, radius_split_notes,
):
    def _partner_fraction_section():
        """Growth against partner fraction at one condition's radius, per level."""
        if partner_bins_df.is_empty() or partner_cond_sel.value is None:
            return mo.vstack([
                mo.md("#### Growth vs partner fraction"),
                radius_split_notes["bins"] or mo.callout(mo.md(
                    "No `partner_fraction_bins` table under `radius_analysis/…/distance/`. "
                    "`growth_radius_analysis` writes it since 2026-09-15 — re-run the stage "
                    "(the sweep is reused, only the condition bundles are redrawn)."
                ), kind="info"),
            ])
        d = partner_bins_df.filter(
            (pl.col("distance_condition") == partner_cond_sel.value)
            & pl.col("growth_rate_mean").is_not_null()
            & (pl.col("n").cast(pl.Float64) >= float(partner_min_n.value))
        ).with_columns(
            ((pl.col("partner_fraction_lo") + pl.col("partner_fraction_hi")) / 2)
            .alias("pf_mid")
        )
        if d.is_empty():
            return mo.vstack([
                mo.md("#### Growth vs partner fraction"),
                mo.hstack([partner_cond_sel, partner_min_n], align="start"),
                mo.md("_No bin passes the cell-count floor at this condition._"),
            ])
        # `level` becomes its DISPLAY string (the tab's own `format_level`), so a
        # numeric dose reads `12` and a medium name reads as itself.
        has_level = "level" in d.columns and d["level"].is_not_null().any()
        d = d.with_columns(
            (pl.col("level").map_elements(format_level, return_dtype=pl.String)
             if has_level else pl.lit("ungrouped")).alias("level")
        )
        # Per POSITION the bin mean is one chamber's reading; the line is the
        # mean over chambers with its 95% CI, per (channel, level): t on n - 1,
        # since a bin may rest on two or three chambers, where 1.96 covers only
        # 70-81%. A bin resting on one chamber gets no CI.
        agg = (
            d.group_by(["channel", "level", "pf_mid"])
            .agg(
                pl.col("growth_rate_mean").mean().alias("growth_rate"),
                pl.col("growth_rate_mean").std().alias("sd"),
                pl.len().alias("n_positions"),
                pl.col("n").sum().alias("cells"),
            )
            .with_columns(
                pl.col("n_positions").map_elements(
                    lambda n: T975.get(int(n) - 1, 1.96) if n > 1 else None,
                    return_dtype=pl.Float64,
                ).alias("_t")
            )
            .with_columns(
                (pl.col("_t") * pl.col("sd") / pl.col("n_positions").sqrt())
                .alias("ci")
            )
            .with_columns(
                (pl.col("growth_rate") - pl.col("ci").fill_null(0)).alias("lo"),
                (pl.col("growth_rate") + pl.col("ci").fill_null(0)).alias("hi"),
            )
            .drop(["_t", "sd"])
            .sort(["channel", "level", "pf_mid"])
        )
        x = alt.X("pf_mid:Q", title="Partner fraction (bin centre)",
                  scale=alt.Scale(domain=[0, 1]))
        colour = alt.Color("level:N", title=AXIS_SHORT, sort=None)
        radius = (
            f"{float(d['condition_radius_microns'].mean()):.1f} µm"
            if "condition_radius_microns" in d.columns else partner_cond_sel.value
        )
        line = (
            alt.Chart(agg)
            .mark_line(point=True)
            .encode(
                x=x, y=alt.Y("growth_rate:Q", title="Growth rate (h⁻¹)"),
                color=colour, detail="channel:N",
                tooltip=["channel", "level", "pf_mid", "growth_rate", "ci",
                         "n_positions", "cells"],
            )
        )
        band = (
            alt.Chart(agg)
            .mark_errorbar()
            .encode(x=x, y=alt.Y("lo:Q", title="Growth rate (h⁻¹)"), y2="hi:Q",
                    color=colour, detail="channel:N")
        )
        chart = (
            alt.layer(band, line)
            .properties(width=380, height=300)
            .facet(column=alt.Column(
                "channel:N", header=cell_type_header(colour_preset, title=None),
            ))
            .properties(
                title=f"Growth vs partner fraction at {partner_cond_sel.value} ({radius}), "
                      "mean over chambers ± 95% CI (t on n − 1)",
            )
        )
        return mo.vstack([
            mo.md(
                "#### Growth vs partner fraction\n\n"
                "The per-cell density panels, binned in fixed 0.1-wide partner-fraction "
                "bins at this condition's radius and averaged over chambers. Partner "
                "fraction in a packed chamber is nearly `1 − own`, so this view carries "
                "the density confound the partial correlations above remove; read the "
                "slope, not the level."
            ),
            mo.hstack([partner_cond_sel, partner_min_n], align="start"),
            figure(
                chart,
                figure_name("growth_vs_partner_fraction", partner_cond_sel.value),
                partner_font,
            ),
        ])

    tab7_partner_section = _partner_fraction_section()
    return (tab7_partner_section,)


@app.cell(hide_code=True)
def _(
    AXIS_SHORT,
    alt,
    cell_type_label,
    colour_preset,
    figure,
    figure_name,
    length_cross_check_df,
    mo,
    np,
    pl,
    radius_channel_sel,
    radius_config_sel,
    radius_corr_df,
    radius_corr_sel,
    radius_font,
    radius_normalise_toggle,
    radius_profile_sel,
    radius_split_notes,
    tab7_partner_section,
):
    def _cross_check_section():
        """ℓ_s (interaction_model) vs the peak radius — they are different."""
        if length_cross_check_df.is_empty():
            return radius_split_notes["cross"] or mo.md("")
        keep = [
            c for c in (
                "split", "channel", "level", "screening_length_um",
                "model_fit_status", "peak_radius_microns",
                "peak_comparable", "agree_with_peak_within_2x",
            ) if c in length_cross_check_df.columns
        ]
        return mo.vstack([
            mo.md(
                "#### Length cross-check — ℓ_s vs peak radius\n\n"
                "`interaction_model`'s **ℓ_s** is a physical screening length √(D/k); "
                "A1's **peak radius** is where the annulus correlation is highest. "
                "They are different quantities: the peak describes the arrangement "
                "and does not validate ℓ_s. Agreement is scored only where the model "
                "passed its gate and the group has a peak — a row failing either is "
                "kept and flagged, never dropped."
            ),
            mo.ui.table(
                length_cross_check_df.select(keep).rename({"level": AXIS_SHORT})
                if "level" in keep else length_cross_check_df.select(keep),
                selection=None,
            ),
        ])

    def _radius_tab():
        if radius_corr_df.is_empty():
            return radius_split_notes["sweep"] or mo.callout(
                mo.md(
                    "No radius correlation data found. "
                    "Run `friendchip growth_radius_analysis` with one or more configurations."
                ),
                kind="info",
            )

        config_labels = sorted(radius_corr_df["config_label"].drop_nulls().unique().to_list())
        channels = sorted(radius_corr_df["channel"].drop_nulls().unique().to_list())
        has_cm = (
            "level" in radius_corr_df.columns
            and radius_corr_df["level"].is_not_null().any()
        )

        selected_labels = radius_config_sel.value or config_labels
        channel = radius_channel_sel.value
        method = "spearman" if radius_corr_sel.value == "Spearman" else "pearson"
        annulus = radius_profile_sel.value.startswith("Annulus")
        corr_col = f"{method}_annulus" if annulus else f"{method}_corr"

        df = (
            radius_corr_df.filter(
                pl.col("config_label").is_in(selected_labels)
                & (pl.col("channel") == channel)
            )
            if channel else pl.DataFrame()
        )

        if df.is_empty() or corr_col not in df.columns:
            plot_out: object = mo.callout(mo.md("No data for this selection."), kind="warn")
        else:
            if radius_normalise_toggle.value and has_cm:
                min_r = df["circle_radius_microns"].min()
                baseline = (
                    df.filter(
                        (pl.col("circle_radius_microns") - min_r).abs()
                        <= 0.05 * float(min_r) + 1e-8
                    )
                    .group_by("config_label")
                    .agg(pl.col(corr_col).mean().alias("_base"))
                )
                df = df.join(baseline, on="config_label", how="left")
                df = df.with_columns(
                    pl.when(pl.col("_base").is_not_null() & (pl.col("_base") != 0))
                    .then(pl.col(corr_col) / pl.col("_base"))
                    .otherwise(None)
                    .alias(corr_col)
                ).drop("_base")

            kind = "annulus correlation" if annulus else "correlation"
            y_label = (
                f"{radius_corr_sel.value} {kind} (normalised)"
                if radius_normalise_toggle.value
                else f"{radius_corr_sel.value} {kind}"
            )

            if has_cm:
                plot_df = (
                    df.group_by(["config_label", "level", "circle_radius_microns"])
                    .agg(pl.col(corr_col).mean())
                    .sort(["config_label", "level", "circle_radius_microns"])
                    .with_columns(
                        (
                            pl.col("config_label")
                            + pl.lit(f" {AXIS_SHORT}=")
                            + pl.col("level").cast(pl.String).fill_null("NA")
                        ).alias("curve_id")
                    )
                )
                line = alt.Chart(plot_df).mark_line(point=True, strokeWidth=1.8).encode(
                    x=alt.X("circle_radius_microns:Q", title="Neighbourhood radius (µm)"),
                    y=alt.Y(f"{corr_col}:Q", title=y_label),
                    color="config_label:N",
                    strokeDash=alt.StrokeDash(
                        "level:N", legend=alt.Legend(title=AXIS_SHORT)
                    ),
                    detail="curve_id:N",
                )
            else:
                plot_df = (
                    df.group_by(["config_label", "circle_radius_microns"])
                    .agg(pl.col(corr_col).mean())
                    .sort(["config_label", "circle_radius_microns"])
                )
                line = alt.Chart(plot_df).mark_line(point=True, strokeWidth=1.8).encode(
                    x=alt.X("circle_radius_microns:Q", title="Neighbourhood radius (µm)"),
                    y=alt.Y(f"{corr_col}:Q", title=y_label),
                    color="config_label:N",
                )

            ref_df = pl.DataFrame({"y": [0.0]})
            ref_line = alt.Chart(ref_df).mark_rule(
                color="black", strokeDash=[4, 4], opacity=0.5
            ).encode(y="y:Q")

            plot_out = figure(
                (line + ref_line).properties(
                    title=(
                        f"{cell_type_label(channel, colour_preset)} — partner "
                        f"density vs growth rate ({radius_corr_sel.value})"
                    ),
                    width=620, height=420,
                ),
                figure_name("radius", corr_col, channel),
                radius_font,
            )

        summary_rows: list[dict] = []
        for lbl in selected_labels:
            lbl_df = radius_corr_df.filter(pl.col("config_label") == lbl)
            ch_list = [channel] if channel else channels
            for ch in ch_list:
                ch_df = lbl_df.filter(pl.col("channel") == ch).drop_nulls(subset=[corr_col])
                if ch_df.is_empty() or corr_col not in ch_df.columns:
                    continue
                agg_ch = (
                    ch_df.group_by("circle_radius_microns")
                    .agg(pl.col(corr_col).mean())
                )
                best_idx = agg_ch[corr_col].abs().arg_max()
                if best_idx is None:
                    continue
                best_row = agg_ch.row(best_idx, named=True)
                summary_rows.append({
                    "config": lbl,
                    "channel": ch,
                    "best_radius_um": round(float(best_row["circle_radius_microns"]), 2),
                    f"best_{corr_col}": round(float(best_row[corr_col]), 4),
                })

        summary_df = pl.DataFrame(summary_rows) if summary_rows else pl.DataFrame()
        summary_section: object = (
            mo.vstack([
                mo.md("#### Best radius per configuration"),
                mo.ui.table(summary_df, selection=None),
            ])
            if not summary_df.is_empty()
            else mo.md("")
        )

        controls = mo.hstack(
            [
                radius_config_sel,
                radius_channel_sel,
                radius_corr_sel,
                radius_profile_sel,
                radius_normalise_toggle,
            ],
            align="start",
        )
        return mo.vstack(
            [controls, plot_out, summary_section, _cross_check_section(),
             tab7_partner_section]
        )

    tab7_content = _radius_tab()
    return (tab7_content,)


# ─── Tab 8 — Single-Cell Physiology ──────────────────────────────────────────
@app.cell(hide_code=True)
def _(analysis_subdir, pl, read_tables, with_level):
    def load_single_cell(experiment_path, axis) -> dict:
        """Load the Phase 2/4 single-cell summary CSVs.

        Phase 4 ``single_cell_analysis`` writes shape/division/decoupling/
        heritability summaries under ``Growth_rates_analysis/single_cell/``;
        Phase 2 ``growth_significance`` writes the per-(channel, level)
        distribution summary under ``Growth_rates_analysis/significance/``. Each
        is optional, and ``single_cell`` is split-aware — on a multi-split
        experiment the tables live in ``single_cell/<split>/`` with a ``_<split>``
        suffix and there is no flat copy at all.
        """
        if experiment_path is None:
            return {}
        sc_dir = analysis_subdir(experiment_path, "single_cell")
        sig_dir = analysis_subdir(experiment_path, "significance")
        # The per-cell growth-metric tables in `significance/` carry `percell_`
        # since 2026-08-19; `singlecell_` there is the pre-rename spelling and
        # names a different runner, so it is read but never written.
        sources = {
            "shape": (sc_dir, ("singlecell_shape_summary.csv",)),
            "division": (sc_dir, ("singlecell_division_summary.csv",)),
            "decoupling": (sc_dir, ("singlecell_decoupling_summary.csv",)),
            "heritability": (sc_dir, ("singlecell_heritability_summary.csv",)),
            "distribution": (
                sig_dir,
                (
                    "percell_distribution_summary.csv",
                    "singlecell_distribution_summary.csv",  # back-compat: pre-2026-08-19
                ),
            ),
            # One file each over every split: what the growth violins are drawn from.
            "spread": (sig_dir, ("percell_growth_violins_chambers.csv",)),
            "spread_bins": (sig_dir, ("percell_growth_violins_bins.csv",)),
        }
        result: dict = {}
        for key, (directory, filenames) in sources.items():
            df = next(
                (t for t in (read_tables(directory, f, axis) for f in filenames)
                 if not t.is_empty()),
                None,
            )
            if df is None or df.is_empty():
                continue
            df = with_level(df, axis)
            if "channel" in df.columns:
                df = df.with_columns(pl.col("channel").cast(pl.String))
            result[key] = df
        return result

    return (load_single_cell,)


@app.cell(hide_code=True)
def _(
    axis, experiment_path, for_split, load_single_cell, mo, narrow, pl,
    position_name, position_number, split_note,
):
    def narrow_named(df):
        """`narrow` for a table that names its positions (`Pos01`): the sidebar holds
        them as the numbers growth_data.csv writes, as text."""
        number = {p: str(position_number(p)) for p in df["position"].unique().to_list()}
        out = narrow(df.with_columns(
            pl.col("position").replace_strict(number, return_dtype=pl.String)))
        return out.with_columns(pl.col("position").map_elements(
            lambda n: position_name(n), return_dtype=pl.String))

    _tables = load_single_cell(experiment_path, axis)
    single_cell_data = {
        k: v for k, v in ((k, for_split(v)) for k, v in _tables.items())
        if not v.is_empty()
    }
    # The growth violins' two tables hold a row per chamber: the sidebar's positions.
    for _k in ("spread", "spread_bins"):
        if _k in single_cell_data and (_rows := narrow_named(single_cell_data[_k])).height:
            single_cell_data[_k] = _rows
        else:
            single_cell_data.pop(_k, None)
    _tables.pop("spread_bins", None)  # the `spread` view's second table, no view itself
    #: The View picker's labels, by table: the picker's and the notes' one
    #: spelling.
    single_cell_views = {
        "Filamentation / Shape": "shape",
        "Division & Generation": "division",
        "Elongation–division decoupling": "decoupling",
        "Growth heritability": "heritability",
        "Distribution (CV / dormancy)": "distribution",
        "Growth spread: whole chamber vs interface": "spread",
    }
    _view_of = {v: k for k, v in single_cell_views.items()}
    # One note per view `for_split` emptied, naming the View it leaves out of
    # the picker.
    _notes = [
        n for n in (split_note(v, what=f"single-cell `{k}` table",
                               view=_view_of[k])
                    for k, v in _tables.items())
        if n is not None
    ]
    single_cell_split_note = mo.vstack(_notes, gap=0.3) if _notes else None
    return single_cell_data, single_cell_split_note, single_cell_views


@app.cell(hide_code=True)
def _(mo, single_cell_data, single_cell_views):
    sc_available = {
        k: v for k, v in single_cell_views.items() if v in single_cell_data
    }
    sc_view_sel = mo.ui.radio(
        options=list(sc_available.keys()),
        value=next(iter(sc_available)) if sc_available else None,
        label="View",
    )
    # The selections of cells the growth violins can set side by side: the whole
    # chamber, then the interfaces from the farthest to the nearest.
    _held = (
        [str(c) for c in single_cell_data["spread"]["cells"].unique().to_list()]
        if "spread" in single_cell_data else []
    )

    def _far(name):
        digits = "".join(c for c in name if c.isdigit() or c == ".")
        return float(digits) if digits else float("inf")

    _cells = {
        (f"interface {_far(c):g} µm" if _far(c) != float("inf") else "whole chamber"): c
        for c in sorted(_held, key=_far, reverse=True)
    }
    sc_cells_sel = mo.ui.multiselect(
        options=_cells, value=list(_cells), label="Cells")
    return sc_available, sc_cells_sel, sc_view_sel


@app.cell(hide_code=True)
def _(alt, json, np, pl):
    # figure-door: built here, shown through `figure` by the single-cell tab.
    def chamber_outline(chambers, width):
        """``(at, density)`` of one violin, each chamber counted once: a copy of the
        runner's `chamber_violin` (its smoothing, 1.5 bins, and the middle 99% it
        draws), held to it by a parity test. ``chambers`` is a list of
        ``(bin numbers, counts)``."""
        from scipy.ndimage import gaussian_filter1d

        pad = 7
        low = min(int(min(i)) for i, _n in chambers) - pad
        high = max(int(max(i)) for i, _n in chambers) + 1 + pad
        mean = np.zeros(high - low)
        for index, counts in chambers:
            counts = np.asarray(counts, dtype=float)
            mean[np.asarray(index, dtype=int) - low] += counts / counts.sum() / width
        density = gaussian_filter1d(mean / len(chambers), 1.5, mode="constant")
        share = np.cumsum(density) / density.sum()
        ends = slice(
            int(np.searchsorted(share, 0.005)), int(np.searchsorted(share, 0.995)) + 1)
        return (np.arange(low, high) * width)[ends], density[ends]

    def spread_frames(chambers, bins, cells, levels, width=0.01):
        """``(outlines, medians)`` of one cell group's growth violins.

        ``chambers`` and ``bins`` are the stage's two tables, narrowed to the group
        and one split; ``cells`` maps a shown name to a selection, in drawing order;
        ``levels`` orders the levels. A violin's ``left`` / ``right`` and a median's
        ``x`` are in levels, the first at 0. Only the chambers the stage drew count.
        """
        step = 0.9 / max(len(cells), 1)
        half = 0.3 if len(cells) == 1 else 0.47 * step
        shown = chambers.filter(
            pl.col("drawn").cast(pl.String).str.to_lowercase() == "true")
        outlines, medians = [], []
        for n, level in enumerate(levels):
            for m, (name, selection) in enumerate(cells.items()):
                held = shown.filter(
                    (pl.col("cells") == selection) & (pl.col("level") == level))
                if held.is_empty():
                    continue
                x = n + (m - (len(cells) - 1) / 2) * step
                binned = bins.filter(
                    (pl.col("cells") == selection)
                    & pl.col("position").is_in(held["position"].to_list()))
                at, density = chamber_outline([
                    ((one["growth_rate"] / width).round().cast(pl.Int64).to_numpy(),
                     one["n_windows"].to_numpy())
                    for one in binned.partition_by("position")
                ], width)
                wide = density / density.max() * half
                outlines.append(pl.DataFrame({
                    "violin": f"{n}/{m}", "cells": name, "growth_rate": at,
                    "left": x - wide, "right": x + wide,
                }))
                medians.append(held.select(
                    "position", pl.lit(name).alias("cells"),
                    pl.lit(x).alias("x"), pl.col("median").cast(pl.Float64),
                    pl.col("n_windows"),
                    pl.lit(str(level)).alias("level"),
                ))
        if not outlines:
            return pl.DataFrame(), pl.DataFrame()
        return pl.concat(outlines), pl.concat(medians)

    def spread_chart(outlines, medians, cells, labels, colour, title, x_title):
        """The violins of one cell group: the whole chamber grey, the interfaces in
        the group's colour, palest farthest; a line joins one chamber's medians."""
        names = list(cells)
        near = [c for c in names if c != "whole chamber"]
        rgb = [int(colour.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]

        def _tint(rank):
            strength = 1.0 if len(near) == 1 else 0.35 + 0.65 * rank / (len(near) - 1)
            return "#" + "".join(
                f"{round(255 - (255 - c) * strength):02x}" for c in rgb)

        fills = ["#8a8a8a" if c == "whole chamber" else _tint(near.index(c))
                 for c in names]
        x_axis = alt.X(
            "left:Q", title=x_title,
            scale=alt.Scale(domain=[-0.55, len(labels) - 0.45], nice=False),
            axis=alt.Axis(
                values=list(range(len(labels))), grid=False,
                labelExpr=f"{json.dumps(labels)}[datum.value]"),
        )
        y = alt.Y("growth_rate:Q", title="Growth rate (h⁻¹)")
        violins = alt.Chart(outlines).mark_area(
            orient="horizontal", stroke="black", strokeWidth=0.8, opacity=1,
        ).encode(
            x=x_axis, x2="right:Q", y=y, detail="violin:N",
            color=alt.Color(
                "cells:N", scale=alt.Scale(domain=names, range=fills),
                legend=alt.Legend(title="Cells")),
        )
        lines = alt.Chart(medians).mark_line(color="#222222", strokeWidth=0.8).encode(
            x="x:Q", y="median:Q", detail="position:N", order="x:Q")
        dots = alt.Chart(medians).mark_point(
            filled=True, fill="white", stroke="#222222", strokeWidth=1, size=36, opacity=1,
        ).encode(
            x="x:Q", y="median:Q",
            tooltip=["position:N", "cells:N", "level:N",
                     alt.Tooltip("median:Q", format=".3f"), "n_windows:Q"])
        return alt.layer(violins, lines, dots).properties(
            width=max(420, 170 * len(labels)), height=340, title=title)

    return spread_chart, spread_frames


@app.cell(hide_code=True)
def _(
    AXIS_LABEL,
    AXIS_NUMERIC,
    AXIS_SHORT,
    CHANNEL_COLORS,
    alt,
    cell_group_fluor,
    cell_group_hexes,
    cell_type_label,
    channel_hex,
    channel_multiselect,
    figure,
    figure_name,
    growth_df,
    level_x,
    mo,
    pl,
    axis,
    sc_available,
    sc_cells_sel,
    sc_view_sel,
    single_cell_font,
    spread_chart,
    spread_frames,
    cell_type_header,
    cell_type_legend,
    colour_preset,
    single_cell_data,
    single_cell_split_note,
):
    #: Where a mixed plate's group finds its fluorophore and cell type: the
    #: growth table's channels and the preset table's (the identity door's).
    _page_channels = sorted(
        ({str(c) for c in growth_df["channel"].drop_nulls().unique().to_list()}
        if "channel" in growth_df.columns else set())
        | ({str(c) for c in CHANNEL_COLORS.get(colour_preset, {})}
           if isinstance(colour_preset, str) else set())
    )

    # A pinned copy of the single-cell stage's division-rate figure note
    #: the notebook overlays the same two rates, so it says what
    # the figure says. Held to the stage's text by the maintainers' test suite.
    _DIVISION_RATE_NOTE = (
        "Split: divisions ÷ tracked cell-hours; "
        "interdivision: 1 ÷ Kaplan-Meier median generation time."
    )
    # back-compat: 2026-12-18 a table without `generation_time_status` holds the
    # median over completed, recorded cycles, which favours short ones.
    _OLD_DIVISION_RATE_NOTE = (
        "Split: divisions ÷ tracked cell-hours; interdivision: 1 ÷ the median completed "
        "cycle, which favours short ones. Re-run `friendchip single_cell_analysis`."
    )
    # The same figure's note on a categorical axis, where it draws the split rate
    # alone; held to the stage's text by the same tests.
    _INTERDIV_NOT_DRAWN_NOTE = "Interdivision rate not drawn: the axis is categorical."

    def _single_cell_tab():
        if not single_cell_data:
            return single_cell_split_note or mo.callout(
                mo.md(
                    "No single-cell physiology data found. Run "
                    "`friendchip single_cell_analysis` (Phase 4: shape / division / "
                    "heritability) and/or `friendchip growth_significance` (Phase 2: "
                    "single-cell distributions)."
                ),
                kind="info",
            )

        if not sc_available:
            return mo.callout(
                mo.md("No single-cell summary tables loaded."), kind="warn"
            )

        scheme = colour_preset
        df = single_cell_data[sc_available[sc_view_sel.value]]

        channels = (
            sorted(df["channel"].drop_nulls().unique().to_list())
            if "channel" in df.columns else []
        )
        # The sidebar holds channel names; a mixed plate's table names each
        # group `<channel>-<CellType>`, kept when its fluorophore is picked.
        _picked = {str(c) for c in channel_multiselect.value}
        sel_channels = [
            c for c in channels if cell_group_fluor(c, _page_channels) in _picked
        ] or channels
        if "channel" in df.columns and sel_channels:
            df = df.filter(pl.col("channel").is_in(sel_channels))

        def _scale(chs):
            # A mixed plate's group in its cell type's colour (`cell_group_hexes`).
            return alt.Scale(
                domain=chs, range=cell_group_hexes(
                    chs, scheme, channel_hex, cell_type_label, _page_channels)
            )

        def _vs_level(frame, ycol, ytitle, title, *, dash_col=None):
            enc = dict(
                x=level_x(),
                y=alt.Y(f"{ycol}:Q", title=ytitle),
                color=alt.Color(
                    "channel:N", scale=_scale(sel_channels),
                    legend=cell_type_legend(colour_preset, channels=sel_channels),
                ),
            )
            if dash_col is not None:
                enc["strokeDash"] = alt.StrokeDash(
                    f"{dash_col}:N", legend=alt.Legend(title="Estimate")
                )
                enc["detail"] = alt.Detail(f"{dash_col}:N")
            return (
                alt.Chart(frame)
                .mark_line(point=True, strokeWidth=2.4)
                .encode(**enc)
                .properties(width=540, height=360, title=title)
            )

        def _stack(frame, cols, names, value_name="value", est_name="estimate"):
            # A column with no value in a split is read as text (and relaxed to
            # text across splits), and a NaN breaks the chart's JSON: each value
            # is a float, a non-finite one no point.
            parts = [
                frame.select(["channel", "level",
                              pl.col(c).cast(pl.Float64, strict=False).alias(value_name)])
                .filter(pl.col(value_name).is_finite())
                .with_columns(pl.lit(name).alias(est_name))
                for c, name in zip(cols, names)
                if c in frame.columns
            ]
            return pl.concat(parts, how="vertical") if parts else pl.DataFrame()

        key = sc_available[sc_view_sel.value]
        chart: object
        rate_note: str | None = None
        if key != "heritability" and "level" not in df.columns:
            # Every view but heritability is per-level. A table with no level
            # column is an ungrouped run, not a broken one — show it as-is
            # rather than drawing an axis the data does not have.
            chart = mo.callout(
                mo.md(
                    f"This table carries no {AXIS_SHORT} column, so the per-"
                    f"{AXIS_SHORT} view is skipped. The summary is below."
                ),
                kind="info",
            )
        elif key == "shape":
            left = _vs_level(df, "median_length_um", "Median cell length (µm)",
                             f"Median length vs {AXIS_SHORT}")
            right = _vs_level(df, "filament_fraction", "Filamented fraction",
                              f"Filamentation vs {AXIS_SHORT}")
            chart = alt.hconcat(left, right)
        elif key == "division":
            # As the stage's figure: the interdivision line on a numeric axis
            # only, and its note says which it drew.
            rate_long = _stack(
                df,
                *((["rate_split", "rate_interdiv"], ["split", "interdivision"])
                  if AXIS_NUMERIC else (["rate_split"], ["split"])),
                value_name="rate",
            )
            panels = []
            if not rate_long.is_empty():
                panels.append(
                    _vs_level(rate_long, "rate", "Division rate (h⁻¹)",
                              f"Division rate vs {AXIS_SHORT}", dash_col="estimate")
                )
                if not AXIS_NUMERIC:
                    rate_note = _INTERDIV_NOT_DRAWN_NOTE
                elif (rate_long.get_column("estimate") == "interdivision").any():
                    rate_note = (
                        _DIVISION_RATE_NOTE if "generation_time_status" in df.columns
                        else _OLD_DIVISION_RATE_NOTE
                    )
            gen = (
                df.with_columns(pl.col("median_generation_time_h")
                                .cast(pl.Float64, strict=False))
                .filter(pl.col("median_generation_time_h").is_finite())
                if "median_generation_time_h" in df.columns else pl.DataFrame()
            )
            if not gen.is_empty():
                panels.append(
                    _vs_level(gen, "median_generation_time_h",
                              "Median generation time (h)",
                              f"Generation time vs {AXIS_SHORT}")
                )
            chart = alt.hconcat(*panels) if panels else mo.md("*No division columns.*")
        elif key == "decoupling":
            # back-compat: a table from before the ln2 fix (2026-09-26) carries
            # `elong_div_ratio`, the
            # same quantity without ln2 (balanced growth read 1); rescale it so
            # both read 1/ln2 ≈ 1.44 = balanced (k_div counts divisions per
            # tracked cell-hour, which equals λ in balanced growth).
            if "elong_div_balance" not in df.columns and "elong_div_ratio" in df.columns:
                df = df.with_columns(  # 0.693… = ln 2
                    (pl.col("elong_div_ratio") / 0.6931471805599453).alias(
                        "elong_div_balance"
                    )
                )
            chart = _vs_level(
                df, "elong_div_balance",
                "Growth per division, λ ÷ (ln2 · k_div) (1.44 = balanced)",
                f"Elongation–division decoupling vs {AXIS_SHORT}",
            )
        elif key == "distribution":
            left = _vs_level(df, "cv", "Coefficient of variation",
                             f"Single-cell growth CV vs {AXIS_SHORT}")
            right = _vs_level(df, "dormant_fraction", "Dormant fraction",
                              f"Dormant fraction vs {AXIS_SHORT}")
            chart = alt.hconcat(left, right)
        elif key == "spread":
            _order = {
                name: c for name, c in sc_cells_sel.options.items()
                if c in sc_cells_sel.value
            }
            _found = df["level"].drop_nulls().unique().to_list()
            _levels = sorted(_found) if AXIS_NUMERIC else [
                v for v in (str(x) for x in axis["levels"]) if v in _found
            ] + sorted(set(map(str, _found)) - {str(x) for x in axis["levels"]})
            _bins = single_cell_data.get("spread_bins", pl.DataFrame())
            panels = []
            for ch, hue in zip(sel_channels, _scale(sel_channels).range, strict=True):
                if _bins.is_empty() or not _order:
                    break
                outlines, medians = spread_frames(
                    df.filter(pl.col("channel") == ch),
                    _bins.filter(pl.col("channel") == ch), _order, _levels)
                if not outlines.is_empty():
                    panels.append(spread_chart(
                        outlines, medians, _order,
                        [f"{v:g}" if isinstance(v, float) else str(v) for v in _levels],
                        hue, cell_type_label(ch, colour_preset), AXIS_LABEL))
            chart = (
                alt.vconcat(*panels).resolve_scale(color="independent") if panels
                else mo.md("*No chamber to draw: pick at least one selection of cells.*")
            )
            rate_note = (
                "Each violin counts every chamber once; a dot is one chamber's median, "
                "a line joins one chamber's medians."
            ) if panels else None
        elif key == "heritability":
            # Heritability is one number per channel — no level axis at all —
            # so a placeholder level is added only to reuse `_stack`.
            stat_long = _stack(
                df.with_columns(pl.lit(0.0).alias("level")),
                ["pearson_r", "spearman_r"], ["Pearson", "Spearman"],
                value_name="r", est_name="statistic",
            )
            if stat_long.is_empty():
                chart = mo.md("*No heritability statistics.*")
            else:
                chart = (
                    alt.Chart(stat_long.drop("level"))
                    .mark_bar()
                    .encode(
                        x=alt.X("statistic:N", title=None),
                        y=alt.Y("r:Q", title="Mother→daughter growth correlation"),
                        color=alt.Color(
                            "channel:N", scale=_scale(sel_channels),
                            legend=cell_type_legend(colour_preset,
                                                    channels=sel_channels),
                        ),
                        column=alt.Column(
                            "channel:N", header=cell_type_header(
                                colour_preset, channels=sel_channels),
                        ),
                    )
                    .properties(width=140, height=320, title="Growth heritability")
                )
        else:
            chart = mo.md("")

        controls = mo.hstack(
            [sc_view_sel, *([sc_cells_sel] if key == "spread" else [])], align="start")
        if isinstance(chart, alt.TopLevelMixin):
            chart = figure(chart, figure_name("single_cell", key), single_cell_font)
        return mo.vstack([
            # A table `for_split` left out (an unsplit run's flat copy) is said,
            # though another stage's table fills the tab.
            *([single_cell_split_note] if single_cell_split_note is not None else []),
            controls,
            chart,
            *([mo.md(f"*{rate_note}*")] if rate_note else []),
            mo.md(f"#### {sc_view_sel.value} — summary table"),
            mo.ui.table(df, selection=None),
        ])

    tab8_content = _single_cell_tab()
    return (tab8_content,)


# ─── Tab 10 — Interaction Model (cross-feeding) ───────────────────────────────
@app.cell(hide_code=True)
def _(analysis_subdir, pl, read_tables, with_level):
    def load_interaction_model(experiment_path, axis) -> pl.DataFrame:
        """Load the Phase B ``interaction_model`` fitted-ℓ_s summary (optional).

        ``interaction_model`` writes ``interaction_model_summary.csv`` under
        ``Growth_rates_analysis/interaction_model/`` — per (channel, level): the
        fitted screened-diffusion interaction length ℓ_s (+SE), the Monod params,
        and R². Empty frame when the stage hasn't run (or was single-channel).
        """
        if experiment_path is None:
            return pl.DataFrame()
        df = read_tables(
            analysis_subdir(experiment_path, "interaction_model"),
            "interaction_model_summary.csv", axis,
        )
        if df.is_empty():
            return df
        df = with_level(df, axis)
        if "channel" in df.columns:
            df = df.with_columns(pl.col("channel").cast(pl.String))
        return df

    def load_interaction_emission(experiment_path, axis) -> pl.DataFrame:
        """Load the JOINT across-level donor-emission fit (optional).

        One row per (channel, level) carrying that level's emission scale ``E_c``
        against the reference level, plus the shared fit's own verdict. Absent on
        an experiment processed before the joint fit shipped, and on a
        single-level axis — an empty frame either way.
        """
        if experiment_path is None:
            return pl.DataFrame()
        df = read_tables(
            analysis_subdir(experiment_path, "interaction_model"),
            "interaction_model_emission_scaling.csv", axis,
        )
        if df.is_empty():
            return df
        df = with_level(df, axis)
        if "channel" in df.columns:
            df = df.with_columns(pl.col("channel").cast(pl.String))
        return df

    def emission_verdict(row: dict) -> str:
        """Why this group's E_c is, or is not, a measurement — in words.

        Reports the verdict the RUNNER recorded (``joint_status`` +
        ``emission_confounded_by_amplitude``) and only explains it; it never
        re-derives the gate. A second implementation of the gate here is exactly
        how a reader comes to believe a refused number.
        """
        status = row.get("joint_status")
        if status is None:
            return "no verdict recorded (table predates the gate)"
        if status == "single_level":
            return "only one level — nothing to compare against"
        if status == "amplitude_negative":
            return "refused: more field goes with LESS growth, so not cross-feeding"
        if status != "ok":
            return f"refused: {status}"
        if row.get("emission_confounded_by_amplitude"):
            return (
                "NOT usable: a uniform-emission fit with a free receiver ceiling "
                "explains this data as well, so E is not evidence about emission"
            )
        if row.get("is_reference"):
            return "reference level — E = 1 by construction, not measured"
        if row.get("emission_scale_pinned"):
            return "E railed to a bound — no value"
        if not row.get("emission_differs_from_reference"):
            return "usable, but E is within 2 SE of the reference"
        return "usable: E differs from the reference level"

    return (emission_verdict, load_interaction_emission, load_interaction_model)


@app.cell(hide_code=True)
def _(
    axis, experiment_path, for_split, load_interaction_emission, load_interaction_model,
    split_note,
):
    _model = load_interaction_model(experiment_path, axis)
    interaction_model_data = for_split(_model)
    _emission = load_interaction_emission(experiment_path, axis)
    interaction_emission_data = for_split(_emission)
    interaction_split_note = split_note(_model, what="interaction-model table")
    interaction_emission_split_note = split_note(_emission, what="joint emission table")
    return (
        interaction_emission_data, interaction_emission_split_note,
        interaction_model_data, interaction_split_note,
    )


@app.cell(hide_code=True)
def _(
    AXIS_SHORT, CHANNEL_COLORS, alt, cell_group_hexes, cell_type_label,
    channel_hex, emission_font, emission_verdict, figure,
    figure_name, growth_df, interaction_emission_data,
    interaction_emission_split_note, interaction_font,
    interaction_model_data, interaction_split_note, level_x, mo, pl,
    cell_type_legend,
    colour_preset,
):
    #: Where a mixed plate's group finds its fluorophore and cell type: the
    #: growth table's channels and the preset table's (the identity door's).
    _page_channels = sorted(
        ({str(c) for c in growth_df["channel"].drop_nulls().unique().to_list()}
        if "channel" in growth_df.columns else set())
        | ({str(c) for c in CHANNEL_COLORS.get(colour_preset, {})}
           if isinstance(colour_preset, str) else set())
    )

    def _emission_section(scale, channels):
        """The JOINT across-level fit — does donor emission change with level?

        The per-level fits above CANNOT answer this: within one level a global
        emission scale is exactly degenerate with K_m, so the question is only
        identifiable when the saturation curve is shared across levels.
        """
        em = interaction_emission_data
        if em is None or em.is_empty():
            return interaction_emission_split_note or mo.md("")
        head = mo.md(
            "#### Donor emission across levels (joint fit)\n\n"
            "Every level fitted **at once** with ℓ_s, A and K_m shared and only "
            "the emission scale `E` and baseline free per level, the lowest level "
            "pinned to `E = 1`. This is the only view that can see emission change "
            f"with {AXIS_SHORT} — inside a single-level fit a global emission scale "
            "is exactly degenerate with K_m.\n\n"
            "**Read `verdict` first.** A shared A is the assumption `E` rests on, so "
            "the runner also fits an equal-parameter rival in which emission is "
            "uniform and the *receiver's* ceiling varies instead; when that rival "
            "explains the data as well, `E` is not evidence about emission."
        )
        rows = [
            {**r, "verdict": emission_verdict(r)}
            for r in em.iter_rows(named=True)
        ]
        keep = [
            c for c in (
                "split", "channel", "level", "emission_scale", "emission_scale_se",
                "emission_differs_from_reference", "emission_scale_pinned",
                "is_reference", "joint_status",
                "emission_confounded_by_amplitude", "r_squared",
                "r_squared_uniform_emission", "r_squared_free_amplitude",
                "delta_r_squared", "verdict",
            ) if c in rows[0]
        ]
        table = pl.DataFrame(rows).select(keep)
        if "level" in keep:
            table = table.rename({"level": AXIS_SHORT})
        parts = [head]

        # Chart only when the axis is present; E is a ratio so the scale is log,
        # and a refused fit is drawn dashed rather than hidden — the runner's own
        # figure does the same, and a withheld verdict reads as "no result".
        if "level" in em.columns and "emission_scale" in em.columns:
            plot_df = em.filter(pl.col("emission_scale").is_not_null())
            if not plot_df.is_empty():
                usable = pl.col("joint_status").eq("ok") & (
                    pl.col("emission_confounded_by_amplitude").fill_null(1) == 0
                ) if "emission_confounded_by_amplitude" in plot_df.columns else (
                    pl.col("joint_status").eq("ok")
                )
                plot_df = plot_df.with_columns(
                    pl.when(usable).then(pl.lit("usable"))
                    .otherwise(pl.lit("not usable")).alias("fit")
                )
                chart = (
                    alt.Chart(plot_df)
                    .mark_line(point=True, strokeWidth=2.2)
                    .encode(
                        x=level_x(),
                        y=alt.Y(
                            "emission_scale:Q",
                            title="Donor emission relative to reference",
                            scale=alt.Scale(type="log"),
                        ),
                        color=alt.Color("channel:N", scale=scale,
                                        legend=cell_type_legend(
                                            colour_preset, channels=channels)),
                        strokeDash=alt.StrokeDash(
                            "fit:N",
                            scale=alt.Scale(
                                domain=["usable", "not usable"],
                                range=[[1, 0], [5, 4]],
                            ),
                            legend=alt.Legend(title="Fit"),
                        ),
                        opacity=alt.Opacity(
                            "fit:N",
                            scale=alt.Scale(
                                domain=["usable", "not usable"], range=[1.0, 0.45]
                            ),
                            legend=None,
                        ),
                    )
                    .properties(
                        width=540, height=360,
                        title=f"Donor emission vs {AXIS_SHORT} (joint fit)",
                    )
                )
                parts.append(figure(chart, figure_name("donor_emission"),
                                    emission_font))
        parts.append(mo.ui.table(table, selection=None))
        return mo.vstack(parts)

    def _interaction_model_tab():
        df = interaction_model_data
        if df is None or df.is_empty():
            return interaction_split_note or mo.callout(
                mo.md(
                    "No interaction-model data found. Run "
                    "`friendchip interaction_model` (needs a two-channel co-culture). "
                    "It fits the screened-diffusion cross-feeding length ℓ_s per "
                    f"(channel, {AXIS_SHORT})."
                ),
                kind="info",
            )
        # `lambda_microns` until the λ/ξ/ℓ_s split; every summary already on disk
        # carries the old spelling, so accept both rather than render an empty tab.
        length_col = next(
            (c for c in ("screening_length_um", "lambda_microns") if c in df.columns),
            None,
        )
        fitted = (
            df.filter(pl.col(length_col).is_not_null())
            if length_col else pl.DataFrame()
        )
        if fitted.is_empty():
            return mo.callout(
                mo.md("Interaction-model summary present but no group fitted an ℓ_s."),
                kind="warn",
            )

        scheme = colour_preset
        channels = sorted(fitted["channel"].drop_nulls().unique().to_list())
        # A fit's receiver group in its cell type's colour (`cell_group_hexes`).
        scale = alt.Scale(
            domain=channels, range=cell_group_hexes(
                channels, scheme, channel_hex, cell_type_label, _page_channels)
        )

        if "level" not in fitted.columns:
            return mo.vstack([
                mo.callout(
                    mo.md(f"Interaction-model summary carries no {AXIS_SHORT} "
                          "column, so the per-level curves are skipped."),
                    kind="info",
                ),
                mo.ui.table(df, selection=None),
            ])

        # `interaction_model` keeps a finite ℓ_s beside `identifiable = 0` for a fit it
        # REFUSED — a flat or absent signal that railed the length to a bound. Its own
        # figure separates the two (solid + error bars vs faded hollow markers, no
        # line); this tab drew every non-null value as one solid connected line, so a
        # refusal read as an ordinary measurement. The verdict is the
        # runner's, read off the column: a second implementation of the gate in a reader
        # is how a refused ℓ_s gets believed. A summary with no `identifiable` column
        # predates the gate, and is "unknown" — not "accepted".
        if "identifiable" in fitted.columns:
            _ident = pl.col("identifiable").cast(pl.Float64, strict=False)
            fitted = fitted.with_columns(
                # A null verdict on a present column is UNKNOWN, not refused —
                # a different statement from "the fit was rejected".
                pl.when(_ident.is_null()).then(pl.lit("unknown"))
                .when(_ident > 0).then(pl.lit("measured"))
                .otherwise(pl.lit("refused (not identifiable)"))
                .alias("verdict")
            )
        else:
            fitted = fitted.with_columns(pl.lit("unknown").alias("verdict"))
        measured = fitted.filter(pl.col("verdict") == "measured")
        refused = fitted.filter(pl.col("verdict") != "measured")

        _y = alt.Y(f"{length_col}:Q", title="Screening length ℓ_s (µm)")
        _colour = alt.Color("channel:N", scale=scale,
                            legend=cell_type_legend(colour_preset, channels=channels))
        _tip = [c for c in ("channel", "level", length_col, "verdict",
                            "fit_status", "saturation_status", "ell_s_support",
                            "model_fit_status")
                if c in fitted.columns]
        _lam_layers = []
        if not measured.is_empty():
            _lam_layers.append(
                alt.Chart(measured).mark_line(point=True, strokeWidth=2.4)
                .encode(x=level_x(), y=_y, color=_colour, tooltip=_tip)
            )
        if not refused.is_empty():
            # Hollow, faint, and NOT connected: a line between refusals claims a
            # trend in values that are not measurements.
            _lam_layers.append(
                alt.Chart(refused)
                .mark_point(size=80, filled=False, strokeWidth=1.2, opacity=0.45)
                .encode(x=level_x(), y=_y, color=_colour, tooltip=_tip)
            )
        lam = alt.layer(*_lam_layers).properties(
            width=540, height=360,
            title=f"Cross-feeding length ℓ_s vs {AXIS_SHORT} — hollow = refused",
        )
        panels = [lam]
        # The producer writes `r_squared`; `fit_r_squared` was this tab's own
        # spelling and matched no column, so the quality panel never rendered on
        # current output. Both are accepted — a legacy summary on
        # disk may carry either.
        r2_col = next(
            (c for c in ("r_squared", "fit_r_squared") if c in fitted.columns),
            None,
        )
        if r2_col is not None:
            r2 = (
                alt.Chart(fitted)
                .mark_point(size=70, filled=True, opacity=0.85)
                .encode(
                    x=level_x(),
                    y=alt.Y(f"{r2_col}:Q", title="Fit R²",
                            scale=alt.Scale(domain=[0, 1])),
                    color=alt.Color("channel:N", scale=scale, legend=None),
                    shape=alt.Shape("verdict:N", title="Fit"),
                    tooltip=_tip + [r2_col],
                )
                .properties(width=540, height=360,
                            title=f"Monod fit quality vs {AXIS_SHORT}")
            )
            panels.append(r2)

        return mo.vstack([
            figure(alt.hconcat(*panels), figure_name("interaction_length"),
                   interaction_font),
            mo.callout(
                mo.md(
                    f"**{refused.height} of {fitted.height} fits carry no "
                    "identifiable ℓ_s** — drawn hollow and unconnected. The value "
                    "is shown for transparency (the optimiser railed it to a "
                    "bound on a flat or absent signal); it is not a length."
                ),
                kind="warn",
            ) if not refused.is_empty() else mo.md(""),
            mo.md("#### Interaction-model summary"),
            mo.ui.table(df, selection=None),
            _emission_section(scale, channels),
        ])

    tab10_content = _interaction_model_tab()
    return (tab10_content,)


# ─── Tab 11 — Lineage Selection ───────────────────────────────────────────────
@app.cell(hide_code=True)
def _(analysis_subdir, pl, read_tables, with_level):
    def load_lineage_selection(experiment_path, axis) -> dict:
        """Load the Phase C ``lineage_selection`` outputs (all optional).

        ``lineage_selection`` writes, under
        ``Growth_rates_analysis/lineage_selection/[<split>/]``: the per
        (channel, level, phenotype) scalar summary (selection strength S_KL +
        differential Δ⟨s⟩) and the long-format fitness landscape. It is
        split-aware, so a multi-split experiment has no flat copy.
        """
        if experiment_path is None:
            return {}
        root = analysis_subdir(experiment_path, "lineage_selection")
        sources = {
            "summary": "lineage_selection_summary.csv",
            "landscape": "lineage_selection_landscape.csv",
        }
        result: dict = {}
        for key, filename in sources.items():
            df = read_tables(root, filename, axis)
            if df.is_empty():
                continue
            df = with_level(df, axis)
            if "channel" in df.columns:
                df = df.with_columns(pl.col("channel").cast(pl.String))
            result[key] = df
        return result

    def division_verdict(summary: pl.DataFrame) -> dict:
        """``{"refused": [(group, reason)], "unvalidated": [(group, reason)]}``:
        the groups whose division links `lineage_selection` refused or could
        not check, from its own ``division_metrics_status`` /
        ``division_status_reason``, read verbatim and never re-derived. A group is ``<channel> <level>``, named once
        however many phenotypes it has. One the chamber geometry already made
        not applicable is left to the summary table, as the runner's figure
        caption leaves it. Both lists are empty for a summary written before
        the verdict existed.

        Args:
            summary: One split's ``lineage_selection_summary.csv``, its level
                column renamed ``level`` by `with_level`.
        """
        out: dict = {"refused": [], "unvalidated": []}
        cols = set(summary.columns)
        if summary.is_empty() or not {"division_metrics_status", "channel"} <= cols:
            return out
        for row in summary.iter_rows(named=True):
            status = row.get("division_metrics_status")
            if status not in out:
                continue
            if "applicable" in cols and str(row["applicable"]).strip().lower() not in (
                "true", "1", "1.0"
            ):
                continue
            group = " ".join(
                str(v) for v in (row["channel"], row.get("level")) if v is not None
            )
            entry = (group, str(row.get("division_status_reason") or "").strip())
            if entry not in out[status]:
                out[status].append(entry)
        return out

    return division_verdict, load_lineage_selection


@app.cell(hide_code=True)
def _(axis, experiment_path, for_split, load_lineage_selection, split_note):
    _tables = load_lineage_selection(experiment_path, axis)
    lineage_selection_data = {
        k: v for k, v in ((k, for_split(v)) for k, v in _tables.items())
        if not v.is_empty()
    }
    # Read where the summary is missing: the note of its own table.
    lineage_selection_split_note = split_note(
        _tables.get("summary"), what="lineage-selection summary table")
    return lineage_selection_data, lineage_selection_split_note


@app.cell(hide_code=True)
def _(lineage_selection_data, mo):
    _summary = lineage_selection_data.get("summary") if lineage_selection_data else None
    if _summary is not None and not _summary.is_empty():
        _phenotypes = (
            sorted(_summary["phenotype"].drop_nulls().unique().to_list())
            if "phenotype" in _summary.columns else ["growth"]
        )
    else:
        _phenotypes = []

    ls_pheno_sel = mo.ui.radio(
        options=_phenotypes, value=_phenotypes[0] if _phenotypes else None,
        label="Phenotype",
    )
    ls_metric_sel = mo.ui.radio(
        options={
            "Selection strength S_KL": "selection_strength_kl",
            "Selection differential Δ⟨s⟩": "selection_differential",
        },
        value="Selection strength S_KL", label="Metric",
    )
    return ls_metric_sel, ls_pheno_sel


@app.cell(hide_code=True)
def _(
    AXIS_NUMERIC,
    AXIS_SHORT,
    alt,
    channel_hex,
    division_verdict,
    figure,
    figure_name,
    landscape_font,
    level_x,
    lineage_selection_data,
    lineage_selection_split_note,
    ls_metric_sel,
    ls_pheno_sel,
    mo,
    pl,
    selection_font,
    cell_type_header,
    cell_type_legend,
    colour_preset,
):
    def _lineage_selection_tab():
        data = lineage_selection_data
        if not data or "summary" not in data:
            return lineage_selection_split_note or mo.callout(
                mo.md(
                    "No lineage-selection data found. Run "
                    "`friendchip lineage_selection` — it contrasts chronological vs "
                    "retrospective lineage statistics to quantify selection strength "
                    f"(S_KL) and the fitness landscape per (channel, {AXIS_SHORT})."
                ),
                kind="info",
            )
        summary = data["summary"]
        if summary.is_empty():
            return mo.callout(
                mo.md("Lineage-selection summary is empty."), kind="warn"
            )

        scheme = colour_preset
        ycol = ls_metric_sel.value
        ytitle = next(k for k, v in {
            "Selection strength S_KL": "selection_strength_kl",
            "Selection differential Δ⟨s⟩": "selection_differential",
        }.items() if v == ycol)

        frame = summary
        if "phenotype" in frame.columns:
            frame = frame.filter(pl.col("phenotype") == ls_pheno_sel.value)
        channels = sorted(frame["channel"].drop_nulls().unique().to_list())
        scale = alt.Scale(
            domain=channels, range=[channel_hex(c, scheme) for c in channels]
        )
        chart: object
        if "level" not in frame.columns:
            chart = mo.callout(
                mo.md(f"Lineage-selection summary carries no {AXIS_SHORT} column, "
                      "so the per-level view is skipped."),
                kind="info",
            )
        else:
            chart = (
                alt.Chart(frame)
                .mark_line(point=True, strokeWidth=2.4)
                .encode(
                    x=level_x(),
                    y=alt.Y(f"{ycol}:Q", title=ytitle),
                    color=alt.Color("channel:N", scale=scale,
                                    legend=cell_type_legend(colour_preset)),
                )
                .properties(width=620, height=400,
                            title=f"{ytitle} vs {AXIS_SHORT} — {ls_pheno_sel.value}")
            )
            chart = figure(
                chart,
                figure_name("lineage_selection", ycol, ls_pheno_sel.value),
                selection_font,
            )

        #: The runner's division verdict, said above the chart: a
        #: refused group's scalars are blank, so it is missing from the lines
        #: with no other word; an unvalidated one's rest on unchecked links.
        verdict = division_verdict(summary)
        division_notes = []
        if verdict["refused"]:
            division_notes.append(mo.callout(mo.md(
                "**Not drawn, division links refused:** `lineage_selection` "
                "refused these groups' division links "
                "(`division_metrics_status` = refused), so their selection "
                "numbers are blank. "
                + "; ".join(
                    f"**{g}**: {r}" if r else f"**{g}**"
                    for g, r in verdict["refused"]
                )
                + ". The reason is `division_status_reason` in the summary below."
            ), kind="warn"))
        if verdict["unvalidated"]:
            division_notes.append(mo.callout(mo.md(
                "**Division links not checked** (`division_metrics_status` = "
                "unvalidated): these groups' numbers are drawn, but rest on "
                "division links validation could not check. "
                + "; ".join(
                    f"**{g}**: {r}" if r else f"**{g}**"
                    for g, r in verdict["unvalidated"]
                )
                + "."
            ), kind="info"))

        blocks = [
            mo.hstack([ls_pheno_sel, ls_metric_sel], align="start"),
            *division_notes,
            chart,
        ]
        landscape = data.get("landscape")
        if landscape is not None and not landscape.is_empty() and (
            "phenotype" in landscape.columns
        ):
            ls = landscape.filter(pl.col("phenotype") == ls_pheno_sel.value)
            if not ls.is_empty() and "fitness_h" in ls.columns:
                # A colour RAMP is arithmetic on the level, so it only applies to
                # a numeric axis; a categorical one gets discrete colours keyed
                # to the level itself.
                colour = (
                    alt.Color("level:Q", title=AXIS_SHORT)
                    if AXIS_NUMERIC and "level" in ls.columns
                    else alt.Color("level:N", title=AXIS_SHORT)
                )
                land_chart = (
                    alt.Chart(ls)
                    .mark_line(point=True, strokeWidth=2.0)
                    .encode(
                        x=alt.X("phenotype_bin:Q", title="Phenotype value"),
                        y=alt.Y("fitness_h:Q",
                                title="Fitness h(s) = ln(p_retro / p_chrono)"),
                        color=colour,
                        facet=alt.Facet(
                            "channel:N", columns=2,
                            header=cell_type_header(colour_preset),
                        ),
                    )
                    .properties(width=300, height=240,
                                title="Fitness landscape")
                )
                blocks.append(mo.md("#### Fitness landscape h(s)"))
                blocks.append(figure(
                    land_chart,
                    figure_name("fitness_landscape", ls_pheno_sel.value),
                    landscape_font,
                ))

        blocks.append(mo.md("#### Lineage-selection summary"))
        blocks.append(mo.ui.table(summary, selection=None))
        return mo.vstack(blocks)

    tab11_content = _lineage_selection_tab()
    return (tab11_content,)


# ─── Tab 9 — Data Quality ─────────────────────────────────────────────────────
@app.cell(hide_code=True)
def _(analysis_subdir, find_tables, glob_through_splits, json, read_tables):
    def load_data_quality(experiment_path) -> dict:
        """Load the ground-truth ``data_quality`` stage outputs (all optional).

        The stage writes a one-glance verdict + per-(pos, channel) summaries +
        figures under ``Growth_rates_analysis/data_quality/[<split>/]``. Each
        piece is best-effort: a missing experiment / stage yields an empty dict.

        Returns only keys it actually found. It used to set ``parity_imgs`` /
        ``qc_img`` / ``montage_imgs`` unconditionally, which made the dict truthy
        even when nothing was read — so the tab's ``if not data_quality_data``
        callout could never fire and the tab rendered *blank*, with neither a
        chart nor an explanation. A record must describe what is actually there.
        """
        if experiment_path is None:
            return {}
        dq_dir = analysis_subdir(experiment_path, "data_quality")
        if not dq_dir.is_dir():
            return {}
        out: dict = {}
        # EVERY verdict, not the first: since the split layout the flat file is
        # an aggregate (`trustworthy` + per-split booleans) and the sections
        # (`invariants`, `parity`, …) live in `<split>/data_quality_verdict_<split>.json`.
        # Reading the flat one alone rendered "TRUSTWORTHY" over four lines
        # each saying FAIL, because every section it looked for was absent
        # (found by rendering, 2026-09-13).
        verdicts = []
        for _split, verdict_p in find_tables(dq_dir, "data_quality_verdict.json"):
            try:
                _verdict = json.loads(verdict_p.read_text())
            except (OSError, ValueError):
                continue
            verdicts.append((_split or "", _verdict))
            # A root (unsplit) run beside named split folders is checked as one
            # more split, `root`: the flat file is then the aggregate and the
            # root's own full verdict is the runner's `root_verdict` block in
            # it, shown as written, like each named split's.
            _root = _verdict.get("root_verdict") if isinstance(_verdict, dict) else None
            if _split is None and isinstance(_root, dict):
                verdicts.append(("root", _root))
        if verdicts:
            out["verdicts"] = verdicts
            out["verdict"] = verdicts[0][1]
        csvs = {
            "report": "data_quality_report.csv",
            "invariants": "data_quality_invariants_summary.csv",
            "parity": "data_quality_parity_summary.csv",
            "parity_l2b": "data_quality_parity_l2b_summary.csv",
            "tracking": "data_quality_tracking_summary.csv",
            "suspects": "data_quality_suspect_tracks.csv",
        }
        for key, name in csvs.items():
            df = read_tables(dq_dir, name)
            if not df.is_empty():
                out[key] = df
        # Recursive: on a split experiment the figures live one level down.
        parity = sorted(
            str(p) for p in glob_through_splits(dq_dir, "data_quality_parity_*.png"))
        if parity:
            out["parity_imgs"] = parity
        qc = glob_through_splits(dq_dir, "data_quality_tracking_qc*.png")
        if qc:
            out["qc_img"] = str(qc[0])
        # "*track_*.png": the montage filename is position-qualified
        # (Pos01_track_1.png) since the fix for montages of different positions
        # overwriting each other; a bare "track_*" matches neither
        # that nor a pre-fix file.
        montage = sorted(
            str(p) for p in glob_through_splits(dq_dir, "*track_*.png"))[:8]
        if montage:
            out["montage_imgs"] = montage
        return out

    return (load_data_quality,)


@app.cell(hide_code=True)
def _(experiment_path, load_data_quality):
    data_quality_data = load_data_quality(experiment_path)
    return (data_quality_data,)


@app.cell(hide_code=True)
def _(data_quality_data, mo):
    def _data_quality_tab():
        if not data_quality_data:
            return mo.callout(
                mo.md(
                    "No data-quality outputs found. Run `friendchip data_quality` "
                    "(or `friendchip reanalyse`, which runs it after growth_analysis)."
                ),
                kind="info",
            )
        parts = []
        for _split, verdict in data_quality_data.get("verdicts") or []:
            trust = verdict.get("trustworthy", False)
            _where = f" — `{_split}`" if _split else ""
            if not any(k in verdict for k in ("invariants", "parity", "parity_l2b", "tracking")):
                # The aggregate: one line, plus which splits carried it.
                _per = verdict.get("per_split") or {}
                parts.append(mo.callout(mo.md(
                    f"**Verdict{_where}: {'TRUSTWORTHY' if trust else 'REVIEW NEEDED'}**"
                    + (" — per split: " + ", ".join(
                        f"{k} {'✓' if v else '✗'}" for k, v in sorted(_per.items())
                    ) if _per else "")
                ), kind="success" if trust else "warn"))
                continue
            inv = verdict.get("invariants", {})
            par = verdict.get("parity", {})
            l2b = verdict.get("parity_l2b", {})
            trk = verdict.get("tracking", {})
            def _state(section):
                """`pass` / `FAIL` / `not evaluated` — never FAIL from absence.

                A section this run did not evaluate, or did not write at all,
                has no verdict; printing FAIL for it invents a failure the
                runner never reported, and put four of them beside a
                TRUSTWORTHY line. `evaluated` is the runner's own
                flag; a section that is simply absent is unevaluated too.
                """
                if not section or section.get("evaluated") is False:
                    return "not evaluated"
                if "pass" not in section:
                    return "not evaluated"
                return "pass" if section.get("pass") else "FAIL"

            _par_val = (
                "n/a" if not par.get("evaluated")
                else format(par.get("max_rel_diff", 0), ".2e")
            )
            _l2b_val = (
                "n/a" if not l2b.get("evaluated")
                else (
                    f"IoU {l2b.get('min_mask_iou', float('nan')):.3f} / "
                    f"corr {l2b.get('min_raw_corr', float('nan')):.3f}"
                )
            )
            # L3 tracking and L1c population are ADVISORY: they never gate the
            # verdict, so "FAIL" beside a TRUSTWORTHY verdict was the reader's
            # own contradiction, not the runner's. Say what the section says.
            _band = (
                "" if "mass_conservation_in_band" not in trk
                else (" (in band)" if trk.get("mass_conservation_in_band")
                      else " (OUT of band)")
            )
            _trk_state = (
                "advisory — does not gate the verdict" if trk.get("advisory")
                else _state(trk)
            )
            _pop = verdict.get("population") or {}
            _collapsed = _pop.get("positions_collapsed") or []
            _washout = _pop.get("positions_strain_washout") or []
            _orphans = _pop.get("positions_orphan_excess") or []
            _pop_line = (
                "" if not _pop.get("evaluated") else
                "\n- Population (advisory): "
                + (f"cells stopped being resolvable in {', '.join(map(str, _collapsed))}; "
                   if _collapsed else "no collapse; ")
                + (f"strain washed out of an intact chamber in {', '.join(map(str, _washout))}; "
                   if _washout else "")
                + (f"orphans outnumber called cells in {', '.join(map(str, _orphans))}"
                   if _orphans else "no orphan excess")
            )
            parts.append(
                mo.callout(
                    mo.md(
                        f"**Verdict{_where}: {'TRUSTWORTHY' if trust else 'REVIEW NEEDED'}**\n\n"
                        f"- Invariants: violation rate "
                        f"{inv.get('violation_rate', 0):.2e} "
                        f"({_state(inv)})\n"
                        f"- Parity (L2a): max rel diff {_par_val} vs tol "
                        f"{par.get('rel_tol', 0):g} "
                        f"({_state(par)})\n"
                        f"- Parity (L2b): min source-vs-h5 {_l2b_val} "
                        f"({_state(l2b)})\n"
                        f"- Tracking: mass-conservation median "
                        f"{trk.get('mass_conservation_median', float('nan')):.3f}"
                        f"{_band}, "
                        f"{trk.get('n_suspect_tracks', 0)} suspect tracks "
                        f"({_trk_state})"
                        f"{_pop_line}"
                    ),
                    kind="success" if trust else "warn",
                )
            )
        for label, key in (
            ("Per (pos, channel) report", "report"),
            ("Invariant violations summary", "invariants"),
            ("Parity summary (L2a)", "parity"),
            ("Registration parity (L2b)", "parity_l2b"),
            ("Tracking QC summary", "tracking"),
            ("Suspect tracks", "suspects"),
        ):
            df = data_quality_data.get(key)
            if df is not None and df.height > 0:
                parts.append(mo.md(f"#### {label}"))
                parts.append(mo.ui.table(df, selection=None))
        figs = [mo.image(src=p) for p in data_quality_data.get("parity_imgs", [])]
        if data_quality_data.get("qc_img"):
            figs.append(mo.image(src=data_quality_data["qc_img"]))
        if figs:
            parts.append(mo.md("#### Parity & tracking-QC figures"))
            parts.append(mo.vstack(figs))
        montage = data_quality_data.get("montage_imgs", [])
        if montage:
            parts.append(mo.md("#### Visual QC montage"))
            parts.append(mo.vstack([mo.image(src=p) for p in montage]))
        return mo.vstack(parts)

    tab9_content = _data_quality_tab()
    return (tab9_content,)


# ─── Depth ───────────────────────────────────────────────────────
@app.cell(hide_code=True)
def _(
    analysis_subdir, axis, experiment_path, for_split, gtime_gated_out, pl,
    read_tables, scope_select, split_note, with_level,
):
    #: `growth_depth_analysis`'s two tables for the sidebar's SCOPE and SPLIT:
    #: `depth_correlations` (one row per position x channel x method) and
    #: `depth_profiles` (one row per position x channel x depth bin), both under
    #: `<scope>/depth_analysis/[<split>/]`, depth in µm from the chamber opening.
    #: Both tables keep every chamber; `in_level_stats` marks the rows the
    #: replicate gate leaves out of the runner's per-level figures. The stage
    #: decides that gate from the whole chamber's `growth_data.csv`
    #: (`cells_per_frame_median`), which every scope's table repeats, so the keys
    #: are the ones the Growth tabs and Growth over time leave out
    #: (`gtime_gated_out`). A mixed-orientation plate names a row's group in
    #: `channel` (`GFP-Prototroph`) and its fluorophore in `fluor_channel`; the
    #: gate and the sidebar's cell types match the fluorophore.
    _gone = {(str(p), str(c), str(s or "")) for p, c, s in gtime_gated_out}

    def _depth_raw(filename):
        if experiment_path is None:
            return pl.DataFrame()
        df = read_tables(
            analysis_subdir(experiment_path, "depth_analysis", scope_select.value),
            filename, axis, scope=scope_select.value,
        )
        if df.is_empty() or not {"position", "channel"} <= set(df.columns):
            return pl.DataFrame()
        return with_level(df, axis)

    def _depth_table(raw):
        if raw.is_empty():
            return pl.DataFrame()
        df = for_split(raw)
        if df is None or df.is_empty():
            return pl.DataFrame()
        _fluor = "fluor_channel" if "fluor_channel" in df.columns else "channel"
        df = df.with_columns(
            pl.col("position").cast(pl.String),
            pl.col("channel").cast(pl.String),
            pl.col(_fluor).cast(pl.String).alias("fluor"),
        )
        return df.with_columns(pl.Series(
            "in_level_stats",
            [(p, c, s) not in _gone for p, c, s in
             df.select(["position", "fluor", "split"]).iter_rows()],
            dtype=pl.Boolean,
        ))

    _corr_raw = _depth_raw("depth_correlations.csv")
    _prof_raw = _depth_raw("depth_profiles.csv")
    depth_corr_df = _depth_table(_corr_raw)
    depth_prof_df = _depth_table(_prof_raw)
    depth_split_note = split_note(_corr_raw, _prof_raw, what="depth table")
    return depth_corr_df, depth_prof_df, depth_split_note


@app.cell(hide_code=True)
def _(depth_corr_df, depth_prof_df, format_level, mo):
    #: The Depth panel's own controls: which correlation the runner wrote, the
    #: levels a profile is drawn for (all by default), and the per-position
    #: traces under the means.
    _methods = (
        sorted(str(m) for m in depth_corr_df["correlation_method"].drop_nulls().unique())
        if "correlation_method" in depth_corr_df.columns else []
    )
    depth_method_select = mo.ui.radio(
        options=_methods or ["pearson"],
        value="pearson" if "pearson" in _methods or not _methods else _methods[0],
        label="Correlation", inline=True,
    )
    _levels = (
        sorted({format_level(v) for v in depth_prof_df["level"].to_list() if v is not None},
               key=lambda s: (not s.replace(".", "", 1).isdigit(),
                              float(s) if s.replace(".", "", 1).isdigit() else 0.0, s))
        if "level" in depth_prof_df.columns else []
    )
    depth_level_select = mo.ui.multiselect(
        options=_levels, value=_levels, label="Levels",
    )
    depth_positions_toggle = mo.ui.checkbox(value=True, label="Show each position")
    return depth_level_select, depth_method_select, depth_positions_toggle


@app.cell(hide_code=True)
def _(
    AXIS_NUMERIC,
    AXIS_SHORT,
    CHANNEL_COLORS,
    T975,
    alt,
    cell_group_colours,
    cell_type_label,
    cell_type_legend,
    channel_hex,
    channel_multiselect,
    colour_preset,
    config,
    depth_corr_df,
    depth_corr_font,
    depth_level_select,
    depth_method_select,
    depth_positions_toggle,
    depth_prof_df,
    depth_profile_font,
    depth_split_note,
    experiment_path,
    figure,
    figure_name,
    format_level,
    level_x,
    mo,
    pl,
    position_multiselect,
    position_name,
    scope_select,
    split_select,
):
    #: The nominal chamber depth names the axis, as on the runner's figures: the
    #: offset that puts zero at the opening assumes it (`is None`, so a set
    #: value survives).
    _chamber = (config or {}).get("chamber") or {}
    _raw_depth = _chamber.get("chamber_depth_microns") if isinstance(_chamber, dict) else None
    _chamber_um = 60.0 if _raw_depth is None else float(_raw_depth)
    _DEPTH_TITLE = f"Depth from the opening (µm, {_chamber_um:g} µm chamber assumed)"

    def _narrow(df):
        if df is None or df.is_empty():
            return df
        return df.filter(
            pl.col("position").is_in(list(position_multiselect.value))
            & pl.col("fluor").is_in(list(channel_multiselect.value))
        )

    #: Where a mixed group's cell type is looked for: every channel the tables
    #: carry, drawn or not, and the preset table's (the identity door's).
    _page_channels = sorted(
        {str(c) for df in (depth_corr_df, depth_prof_df) if "fluor" in df.columns
         for c in df["fluor"].unique().to_list()}
        | ({str(c) for c in CHANNEL_COLORS.get(colour_preset, {})}
           if isinstance(colour_preset, str) else set())
    )

    def _channel_colour(d, channels):
        # Each group by its cell type (`cell_group_colours`), never
        # `channel_hex(group)`, the fluorophore's colour on a mixed plate.
        return alt.Color(
            "channel:N",
            scale=alt.Scale(domain=channels, range=cell_group_colours(
                channels, d, colour_preset, channel_hex, cell_type_label,
                _page_channels)),
            # The legend names the chart's own domain, which may hold a mixed
            # plate's `<channel>-<CellType>` groups, as the panels do.
            legend=cell_type_legend(colour_preset, channels=channels),
        )

    def _correlation_chart(d):
        method = depth_method_select.value
        d = d.filter(
            (pl.col("correlation_method") == method)
            & pl.col("correlation").cast(pl.Float64, strict=False).is_not_null()
        ).with_columns(pl.col("correlation").cast(pl.Float64, strict=False))
        if d.is_empty():
            return mo.md(f"_No {method} correlation with a value in this selection._")
        has_level = "level" in d.columns and d["level"].is_not_null().any()
        channels = sorted(d["channel"].unique().to_list())
        x = level_x() if has_level else alt.X("channel:N", title="Cell type")
        tip = [c for c in (
            "position", "channel", "level", "correlation", "correlation_p",
            "correlation_p_method", "n_observations", "n_tracks", "in_level_stats",
        ) if c in d.columns]
        y_title = f"Growth vs distance from the opening ({method} r)"
        enc = {
            "x": x,
            "y": alt.Y("correlation:Q", title=y_title),
            "color": _channel_colour(d, channels),
            "tooltip": tip,
        }
        # Filled: in the level statistics; hollow: left out by the gate.
        layers = [
            alt.Chart(d).mark_rule(color="#999999", strokeDash=[4, 3])
            .encode(y=alt.datum(0)),
            alt.Chart(d.filter(pl.col("in_level_stats")))
            .mark_point(size=70, filled=True).encode(**enc),
            alt.Chart(d.filter(~pl.col("in_level_stats")))
            .mark_point(size=70, filled=False, strokeWidth=1.6).encode(**enc),
        ]
        if has_level and AXIS_NUMERIC:
            # The runner's figure: mean ± 95% CI over the chambers the gate
            # keeps, drawn only on a numeric level (a categorical one has no
            # order to join).
            kept = d.filter(pl.col("in_level_stats"))
            if not kept.is_empty():
                agg = (
                    kept.group_by(["channel", "level"])
                    .agg(pl.col("correlation").mean().alias("mean_r"),
                         pl.col("correlation").std().alias("sd"),
                         pl.len().alias("n_positions"))
                    .with_columns(pl.col("n_positions").map_elements(
                        lambda n: T975.get(int(n) - 1, 1.96) if n > 1 else None,
                        return_dtype=pl.Float64,
                    ).alias("_t"))
                    .with_columns((pl.col("_t") * pl.col("sd")
                                   / pl.col("n_positions").sqrt()).alias("ci"))
                    .with_columns(
                        (pl.col("mean_r") - pl.col("ci").fill_null(0)).alias("lo"),
                        (pl.col("mean_r") + pl.col("ci").fill_null(0)).alias("hi"),
                    )
                    .sort(["channel", "level"])
                )
                layers.append(alt.Chart(agg).mark_errorbar().encode(
                    x=level_x(), y=alt.Y("lo:Q", title=y_title), y2="hi:Q",
                    color=_channel_colour(d, channels)))
                layers.append(alt.Chart(agg).mark_line(strokeWidth=2.2).encode(
                    x=level_x(), y=alt.Y("mean_r:Q", title=y_title),
                    color=_channel_colour(d, channels),
                    tooltip=["channel", "level", "mean_r", "ci", "n_positions"]))
        chart = alt.layer(*layers).properties(
            width=620, height=360,
            title=alt.TitleParams(
                f"Growth vs distance from the opening, per chamber ({method} r)",
                subtitle=(
                    f"scope {scope_select.value}; split {split_select.value}; one point "
                    "per chamber, hollow = left out of the level statistics"
                    + ("; line = mean ± 95% CI over the kept chambers"
                       if has_level and AXIS_NUMERIC else "")
                ),
            ),
        )
        return figure(chart, figure_name("depth_correlation", method, scoped=True),
                      depth_corr_font)

    def _profile_chart(d):
        d = d.with_columns(
            pl.col("depth_bin_center_um").cast(pl.Float64, strict=False),
            pl.col("mean_growth_rate").cast(pl.Float64, strict=False),
        ).filter(pl.col("depth_bin_center_um").is_not_null()
                 & pl.col("mean_growth_rate").is_not_null())
        has_level = "level" in d.columns and d["level"].is_not_null().any()
        if has_level:
            picked = set(depth_level_select.value)
            d = d.with_columns(pl.col("level").map_elements(
                format_level, return_dtype=pl.String).alias("level_label"))
            d = d.filter(pl.col("level_label").is_in(list(picked)))
            order = [v for v in depth_level_select.options if v in picked]
        else:
            d = d.with_columns(pl.lit("all positions").alias("level_label"))
            order = ["all positions"]
        if d.is_empty():
            return mo.md("_No depth profile for that combination._")
        kept = d.filter(pl.col("in_level_stats"))
        agg = (
            kept.group_by(["channel", "level_label", "depth_bin_center_um"])
            .agg(pl.col("mean_growth_rate").mean().alias("growth_rate"),
                 pl.col("mean_growth_rate").std().alias("sd"),
                 pl.len().alias("n_positions"))
            .with_columns(pl.col("n_positions").map_elements(
                lambda n: T975.get(int(n) - 1, 1.96) if n > 1 else None,
                return_dtype=pl.Float64,
            ).alias("_t"))
            .with_columns((pl.col("_t") * pl.col("sd")
                           / pl.col("n_positions").sqrt()).alias("ci"))
            .with_columns(
                (pl.col("growth_rate") - pl.col("ci").fill_null(0)).alias("lo"),
                (pl.col("growth_rate") + pl.col("ci").fill_null(0)).alias("hi"),
            )
            .sort(["channel", "level_label", "depth_bin_center_um"])
        ) if not kept.is_empty() else None
        # Levels are coloured by RANK in their declared order, never by value: a
        # colour ramp is not a dose axis.
        colour = alt.Color("level_label:N", title=AXIS_SHORT if has_level else "",
                           sort=order, scale=alt.Scale(domain=order))
        x = alt.X("depth_bin_center_um:Q", title=_DEPTH_TITLE)
        y_title = "Mean per-window growth (h⁻¹, signed)"
        # A faceted layer needs ONE data source: the positions and the means
        # are one frame, told apart by `kind`.
        rows = [d.select([
            "position", "channel", "level_label", "depth_bin_center_um",
            "mean_growth_rate", "n_observations", "in_level_stats",
        ]).with_columns(pl.lit("position").alias("kind"))]
        if agg is not None and not agg.is_empty():
            rows.append(agg.drop(["sd", "_t"]).with_columns(pl.lit("mean").alias("kind")))
        # Each panel names its cell type, as every legend here does.
        allrows = pl.concat(rows, how="diagonal_relaxed").with_columns(
            pl.col("channel").map_elements(
                lambda c: cell_type_label(c, colour_preset), return_dtype=pl.String,
            ).alias("cell_type"),
        )
        layers = []
        if depth_positions_toggle.value:
            layers.append(
                alt.Chart().transform_filter("datum.kind === 'position'")
                .mark_line(strokeWidth=0.8, opacity=0.35).encode(
                    x=x, y=alt.Y("mean_growth_rate:Q", title=y_title), color=colour,
                    detail="position:N",
                    strokeDash=alt.condition(
                        "datum.in_level_stats", alt.value([1, 0]), alt.value([3, 3])),
                    tooltip=["position", "channel", "level_label",
                             "depth_bin_center_um", "mean_growth_rate",
                             "n_observations", "in_level_stats"],
                )
            )
        if agg is not None and not agg.is_empty():
            _means = alt.Chart().transform_filter("datum.kind === 'mean'")
            layers.append(_means.mark_errorbar().encode(
                x=x, y=alt.Y("lo:Q", title=y_title), y2="hi:Q", color=colour))
            layers.append(_means.mark_line(
                point=alt.OverlayMarkDef(size=30), strokeWidth=2.4).encode(
                x=x, y=alt.Y("growth_rate:Q", title=y_title), color=colour,
                tooltip=["channel", "level_label", "depth_bin_center_um",
                         "growth_rate", "ci", "n_positions"]))
        if not layers:
            return mo.md("_Every position here is left out of the level statistics._")
        panels = [cell_type_label(c, colour_preset)
                  for c in sorted(allrows["channel"].unique().to_list())]
        # Each cell type on its own growth scale: the two strains' rates can
        # differ by an order of magnitude.
        chart = alt.layer(*layers, data=allrows).properties(
            width=420, height=300,
        ).facet(
            column=alt.Column("cell_type:N", title="Cell type", sort=panels),
        ).resolve_scale(y="independent").properties(title=alt.TitleParams(
            "Growth vs distance from the opening — mean over positions (± 95% CI)",
            subtitle=(
                f"scope {scope_select.value}; split {split_select.value}; faint = "
                "each position (dashed = left out of the mean); zero is the opening, "
                "the deep edge the closed end"
            ),
        ))
        return figure(chart, figure_name("depth_profile", scoped=True),
                      depth_profile_font)

    def _depth_tab():
        if experiment_path is None:
            return mo.callout(mo.md("Enter an experiment directory to begin."), kind="info")
        if depth_corr_df.is_empty() and depth_prof_df.is_empty():
            return depth_split_note or mo.callout(mo.md(
                f"No `growth_depth_analysis` output for scope `{scope_select.value}` "
                f"(`{scope_select.value}/depth_analysis/`), split "
                f"`{split_select.value}`. Run `friendchip growth_depth_analysis` on "
                "this experiment."
            ), kind="warn")
        corr = _narrow(depth_corr_df)
        prof = _narrow(depth_prof_df)
        gone = sorted({
            (int(p) if str(p).isdigit() else p, c)
            for df in (depth_corr_df, depth_prof_df) if not df.is_empty()
            for p, c in df.filter(~pl.col("in_level_stats"))
            .select(["position", "fluor"]).unique().iter_rows()
        }, key=lambda t: (not isinstance(t[0], int), str(t[0]).zfill(6), str(t[1])))
        gone_note = mo.md(
            "_Left out of the level means by the sparse-cell / coupled / declared "
            "gate (named in the sidebar; the runner's per-level figures leave them "
            "out too, its tables keep them): "
            + ", ".join(
                (position_name(p) if isinstance(p, int) else str(p))
                + f" {cell_type_label(c, colour_preset)}"
                for p, c in gone
            ) + "._"
        ) if gone else mo.md("")
        blocks = [
            mo.md(f"""
            Each cell's per-window growth rate against its distance from the
            chamber opening, from `growth_depth_analysis`, for the sidebar's scope
            (`{scope_select.value}`) and split. Zero is the opening, onto the
            medium channel; the deep edge is the closed end. The crop leaves the
            entrance out, so every depth is anchored on the nominal chamber depth
            (`chamber.chamber_depth_microns`, {_chamber_um:g} µm), and depths near
            the opening carry about 2 µm of tolerance.

            Neither view is adjusted for anything: distance from the opening is
            entangled with local cell density and with where the partner sits.
            The adjusted reading is the `depth_um` term of `partner_effect`
            (`growth_radius_analysis`). The level is assigned by position, so a
            difference between levels within one experiment is descriptive.
            """),
            mo.md("#### Correlation per chamber"),
            depth_method_select,
        ]
        if corr is None or corr.is_empty():
            blocks.append(mo.md("_No `depth_correlations` rows in this selection._"))
        else:
            blocks.append(_correlation_chart(corr))
            blocks.append(mo.md(
                "_`correlation` is scipy's r over every cell-frame of the chamber; "
                "`correlation_p` is clustered by track (`correlation_p_method`), as "
                "the stage wrote them. Both are blank when the stage could not "
                "compute them._"
            ))
        blocks += [
            mo.md("#### Profile along the chamber"),
            mo.hstack([depth_level_select, depth_positions_toggle],
                      justify="start", align="center"),
        ]
        if prof is None or prof.is_empty():
            blocks.append(mo.md("_No `depth_profiles` rows in this selection._"))
        else:
            blocks.append(_profile_chart(prof))
        blocks.append(gone_note)
        if corr is not None and not corr.is_empty():
            blocks.append(mo.md("#### `depth_correlations` (every chamber)"))
            blocks.append(mo.ui.table(
                corr.filter(pl.col("correlation_method") == depth_method_select.value)
                .drop(["fluor"]),
                selection=None,
            ))
        return mo.vstack(blocks)

    depth_content = _depth_tab()
    return (depth_content,)


# ─── Partner effect ──────────────────────────────────────────────
@app.cell(hide_code=True)
def _(
    analysis_subdir, axis, experiment_path, for_split, growth_df, pl, re,
    read_level_csv,
):
    #: `growth_radius_analysis`'s `partner_effect_<R>um_whole_chamber.csv`: one
    #: table per distance at the `whole_chamber/radius_analysis/` root, one row
    #: per (split, channel, level) holding the fit
    #: `growth ~ chamber + partner + own + depth` as the stage wrote it. Whole
    #: chamber only, whatever the sidebar's scope: distance is a covariate there,
    #: over every window of every cell. Not split-partitioned, so `read_tables`
    #: (which tags a flat file "") cannot read it: the split is a COLUMN,
    #: spelled as tracking spells it (`Split A`, `__root__` unsplit), and is
    #: turned into the token the sidebar offers before `for_split`.
    def partner_effect_split_token(label):
        """COPY of `io.splits.split_label_or_none` (a template cannot import
        FriendChip), held to it by `ExplorePartnerEffectTabTests`: the
        sanitised split token, "" for the unsplit run or a label naming
        nothing."""
        if label is None or str(label) == "__root__":
            return ""
        text = str(label).strip().lower()
        if not text or not re.search(r"[a-z0-9]", text):
            return ""
        parts = re.split(r"[^a-z0-9+-]+", text)
        while parts and not parts[0]:
            parts.pop(0)
        while parts and not parts[-1]:
            parts.pop()
        return "-".join(parts)

    _NUMERIC = (
        "distance_um", "n_rows", "n", "b_partner", "b_partner_se", "ci95_lo",
        "ci95_hi", "b_own", "b_own_se", "b_depth", "b_depth_se", "intercept",
        "r_squared", "vif", "partner_significant", "n_positions", "n_tracks",
        "vif_unreliable",
    )
    #: The growth table's channels: a mixed-orientation plate names a fit's
    #: group `<channel>-<CellType>` (`GFP-Prototroph`), and the sidebar's cell
    #: types and the gate match the channel.
    _known = sorted(
        (str(c) for c in growth_df["channel"].drop_nulls().unique().to_list())
        if "channel" in growth_df.columns else [],
        key=len, reverse=True,
    )

    def _fluor(group):
        g = str(group)
        return next((c for c in _known if g == c or g.startswith(c + "-")), g)

    def _load_partner_effect():
        if experiment_path is None:
            return pl.DataFrame()
        root = analysis_subdir(experiment_path, "radius_analysis")
        frames = []
        for path in sorted(root.glob("partner_effect_*um_whole_chamber.csv")):
            try:
                df = read_level_csv(path, axis, infer_schema_length=None)
            except Exception:  # noqa: BLE001 - besteffort
                continue
            if df.is_empty() or not {"split", "channel", "level"} <= set(df.columns):
                continue
            frames.append(df.with_columns(
                pl.col("split").cast(pl.String).alias("split_written"),
                pl.col("channel").cast(pl.String),
                pl.col("level").cast(pl.String),
                *(pl.col(c).cast(pl.Float64, strict=False).fill_nan(None)
                  for c in _NUMERIC if c in df.columns),
            ))
        if not frames:
            return pl.DataFrame()
        df = pl.concat(frames, how="diagonal_relaxed")
        return df.with_columns(
            pl.col("split_written").map_elements(
                partner_effect_split_token, return_dtype=pl.String,
            ).alias("split"),
            pl.col("channel").map_elements(_fluor, return_dtype=pl.String)
            .alias("fluor"),
        )

    partner_effect_all = _load_partner_effect()
    partner_effect_df = (
        for_split(partner_effect_all) if not partner_effect_all.is_empty()
        else partner_effect_all
    )
    return partner_effect_all, partner_effect_df, partner_effect_split_token


@app.cell(hide_code=True)
def _(mo, partner_effect_all):
    #: The Partner Effect panel's own controls: which distance's table (the
    #: discs are nested, so one at a time and never an axis), and which of the
    #: fit's three terms the chart draws.
    _distances = (
        sorted({float(d) for d in partner_effect_all["distance_um"].drop_nulls().to_list()})
        if "distance_um" in partner_effect_all.columns else []
    )
    _opts = {f"{d:g} µm": d for d in _distances}
    partner_effect_distance = mo.ui.radio(
        options=_opts or {"(none)": None},
        value=next(iter(_opts), "(none)"),
        label="Partner and own fraction within", inline=True,
    )
    partner_effect_term = mo.ui.radio(
        options={
            "Partner (b_partner)": "b_partner",
            "Own (b_own)": "b_own",
            "Depth (b_depth)": "b_depth",
        },
        value="Partner (b_partner)", label="Term", inline=True,
    )
    return partner_effect_distance, partner_effect_term


@app.cell(hide_code=True)
def _(
    CHANNEL_COLORS,
    alt,
    cell_group_colours,
    cell_type_label,
    cell_type_legend,
    channel_hex,
    channel_multiselect,
    colour_preset,
    experiment_path,
    figure,
    figure_name,
    gtime_gated_out,
    mo,
    partner_effect_all,
    partner_effect_df,
    partner_effect_distance,
    partner_effect_font,
    partner_effect_term,
    pl,
    position_name,
    split_note,
    split_select,
):
    #: What each term is, in the stage's units (`partner_effect_adjusted`: the
    #: fractions per 0.1, depth per 10 µm; the growth rate in h⁻¹).
    _TERMS = {
        "b_partner": ("b_partner_se", "h⁻¹ per 0.1 partner fraction"),
        "b_own": ("b_own_se", "h⁻¹ per 0.1 own-strain fraction"),
        "b_depth": ("b_depth_se", "h⁻¹ per 10 µm from the opening"),
    }

    #: Where a mixed group's cell type is looked for: every channel the tables
    #: carry, drawn or not, and the preset table's (the identity door's).
    _page_channels = sorted(
        ({str(c) for c in partner_effect_all["fluor"].unique().to_list()}
         if "fluor" in partner_effect_all.columns else set())
        | ({str(c) for c in CHANNEL_COLORS.get(colour_preset, {})}
           if isinstance(colour_preset, str) else set())
    )

    def _split_name():
        return ("unsplit" if split_select.value == "(unsplit)"
                else str(split_select.value))

    def _level_applies_note(d):
        """`level_applies` as the stage wrote it: 1, 0 or blank (unknown)."""
        if "axis_factor" in d.columns and set(
            d["axis_factor"].drop_nulls().to_list()) == {"Pooled"}:
            return mo.md("")  # no grouping factor, so no treatment to place
        vals = set()
        for v in (d["level_applies"].to_list() if "level_applies" in d.columns else []):
            vals.add("" if v is None or v != v else str(int(v)))
        notes = []
        if "1" in vals:
            notes.append(
                "`level_applies` = 1: `analysis.factors.dose_splits` names this "
                "split, so each level's treatment was applied in it."
            )
        if "0" in vals:
            notes.append(
                "`level_applies` = 0: this split is not one of "
                "`analysis.factors.dose_splits`, so the level labels name groups "
                "of positions, not a treatment applied in this split."
            )
        if "" in vals or not vals:
            notes.append(
                "`level_applies` is blank (unknown, not 0): "
                "`analysis.factors.dose_splits` was not declared when the stage "
                "ran, so it could not say whether this split received the "
                "treatment."
            )
        return mo.callout(mo.md(" ".join(notes)), kind="info")

    def _chart(d, term, order, distance):
        se_col, unit = _TERMS[term]
        fitted = d.filter(pl.col(term).is_not_null())
        if term == "b_partner":
            bars = fitted.with_columns(
                pl.col("ci95_lo").alias("lo"), pl.col("ci95_hi").alias("hi"))
            bar_words = ("bars = the 95% CI the stage wrote (t on n_tracks − 1, "
                         "SE clustered by track)")
        else:
            bars = fitted.with_columns(
                (pl.col(term) - pl.col(se_col)).alias("lo"),
                (pl.col(term) + pl.col(se_col)).alias("hi"),
            )
            bar_words = ("bars = ± 1 SE as written (clustered by track); the "
                         "stage writes no interval for this term")
        bars = bars.with_columns(pl.col("channel").map_elements(
            lambda c: cell_type_label(c, colour_preset), return_dtype=pl.String,
        ).alias("cell_type"))
        channels = sorted(bars["channel"].unique().to_list())
        panels = [cell_type_label(c, colour_preset) for c in channels]
        factors = set(bars["axis_factor"].drop_nulls().to_list()) if (
            "axis_factor" in bars.columns) else set()
        x_title = (
            "All positions (no grouping factor)" if factors == {"Pooled"}
            else "Level of " + " / ".join(sorted(factors - {"Pooled"}))
            if factors else "Level"
        )
        x = alt.X(
            "level_shown:N", title=x_title, sort=order,
            axis=alt.Axis(labelAngle=-30, labelLimit=400,
                          labelExpr="split(datum.label, ' + ')"),
        )
        y_title = f"{term} ({unit})"
        colour = alt.Color(
            "channel:N",
            # Each group by its cell type (`cell_group_colours`), never
            # `channel_hex(group)`, the fluorophore's colour on a mixed plate.
            scale=alt.Scale(domain=channels, range=cell_group_colours(
                channels, bars, colour_preset, channel_hex, cell_type_label,
                _page_channels)),
            # The legend names the chart's own domain, which may hold a mixed
            # plate's `<channel>-<CellType>` groups, as the panels do.
            legend=cell_type_legend(colour_preset, channels=channels),
        )
        tip = [c for c in (
            "channel", "level", "split_written", term, se_col, "ci95_lo",
            "ci95_hi", "n", "n_rows", "n_positions", "n_tracks", "r_squared",
            "vif", "vif_unreliable", "partner_significant", "se_method",
        ) if c in bars.columns]
        base = alt.Chart()
        layers = [
            base.mark_rule(color="#999999", strokeDash=[4, 3]).encode(y=alt.datum(0)),
            base.mark_errorbar(ticks=True).encode(
                x=x, y=alt.Y("lo:Q", title=y_title), y2="hi:Q", color=colour),
            # Filled: the stage's fit; hollow: the stage flags the partner
            # term as collinear (`vif_unreliable`).
            base.transform_filter("datum.vif_unreliable != 1")
            .mark_point(size=80, filled=True)
            .encode(x=x, y=alt.Y(f"{term}:Q", title=y_title), color=colour,
                    tooltip=tip),
            base.transform_filter("datum.vif_unreliable == 1")
            .mark_point(size=80, filled=False, strokeWidth=1.8)
            .encode(x=x, y=alt.Y(f"{term}:Q", title=y_title), color=colour,
                    tooltip=tip),
        ]
        sub = (
            f"whole chamber; split {_split_name()}; partner and own fraction "
            f"within {distance:g} µm; {bar_words}; hollow = vif_unreliable"
            + ("" if term == "b_partner" else " (the partner term's flag)")
        )
        chart = alt.layer(*layers, data=bars).properties(
            width=max(220, 70 * len(order)), height=300,
        ).facet(
            column=alt.Column("cell_type:N", title="Cell type", sort=panels),
        ).resolve_scale(y="independent").properties(title=alt.TitleParams(
            f"Partner-effect fit, {term} per level",
            subtitle=[sub] + (
                ["y-scales differ per panel — compare sign and trend, not height"]
                if len(panels) > 1 else []
            ),
        ))
        token = f"{distance:g}".replace(".", "p") + "um"
        return figure(chart, figure_name("partner_effect", term, token),
                      partner_effect_font)

    def _partner_effect_tab():
        if experiment_path is None:
            return mo.callout(mo.md("Enter an experiment directory to begin."), kind="info")
        if partner_effect_all.is_empty():
            return mo.callout(mo.md(
                "No `partner_effect_<R>um_whole_chamber.csv` under "
                "`whole_chamber/radius_analysis/`. `growth_radius_analysis` writes "
                "one per configured distance once `proximity` has run; run "
                "`friendchip growth_radius_analysis` on this experiment."
            ), kind="warn")
        if partner_effect_df.is_empty():
            _note = split_note(partner_effect_all, what="partner-effect table")
            if _note is not None:
                return _note
            _written = sorted(
                {str(s) for s in partner_effect_all["split_written"].drop_nulls().to_list()})
            return mo.callout(mo.md(
                f"The partner-effect tables hold no row for split "
                f"`{_split_name()}`; they hold "
                + ", ".join(f"`{s}`" for s in _written) + "."
            ), kind="warn")
        distance = partner_effect_distance.value
        term = partner_effect_term.value
        d = partner_effect_df.filter(
            (pl.col("distance_um") == distance)
            & pl.col("fluor").is_in(list(channel_multiselect.value))
        ) if distance is not None else pl.DataFrame()
        # The stage's level order (its rows' order); nothing is parsed out of
        # the label, which is display text (`Cm 12`, a medium name, `all`). The
        # rows run channel by channel, so a level one group lacks would land
        # last if read from the first group alone: every (split, channel)
        # group's sequence at this distance is merged, each level inserted
        # after the one before it in its own group.
        order = []
        if distance is not None:
            _at = partner_effect_all.filter(pl.col("distance_um") == distance)
            _seqs = {}
            for _s, _c, _lv in _at.select(
                    ["split_written", "channel", "level"]).iter_rows():
                _seqs.setdefault((_s, _c), [])
                if _lv not in _seqs[(_s, _c)]:
                    _seqs[(_s, _c)].append(_lv)
            for _seq in sorted(_seqs.values(), key=len, reverse=True):
                for _i, _lv in enumerate(_seq):
                    if _lv in order:
                        continue
                    _prev = next((x for x in reversed(_seq[:_i]) if x in order), None)
                    order.insert(0 if _prev is None else order.index(_prev) + 1, _lv)
        _here = set(d["level"].to_list()) if not d.is_empty() else set()
        order = [lv for lv in order if lv in _here]
        d = d.with_columns(pl.col("level").alias("level_shown")) if not d.is_empty() else d
        blocks = [
            mo.md("""
            The density- and depth-adjusted partner effect from
            `growth_radius_analysis`, for the sidebar's split, as the stage wrote
            it in `partner_effect_<R>um_whole_chamber.csv`. Per cell type and
            level the stage fits, over every sliding window of the whole chamber,

            `growth = b0[chamber] + b_partner·partner + b_own·own + b_depth·depth`

            with `partner` and `own` the partner and own-strain fractions within
            the chosen distance and `depth` the distance from the chamber
            opening; each chamber has its own intercept, so the slopes are
            within-chamber associations, and the standard errors are clustered
            by track. All three terms are read together; none is a nuisance
            term. The fractions are reported per 0.1 and depth per 10 µm.

            The table is the whole chamber's whatever the sidebar's scope, and
            each fit pools its level's chambers, so the sidebar's *Positions*
            do not narrow it (its *Cell types* do). The distances are nested
            discs (a partner within 5 µm is also within 15 µm), so the tables
            are read one distance at a time. The level is assigned by position,
            so a difference between levels within one experiment is descriptive.
            """),
            mo.hstack([partner_effect_distance, partner_effect_term],
                      justify="start", align="center", gap=2),
        ]
        if d.is_empty():
            blocks.append(mo.md("_No row for this distance and these cell types._"))
            return mo.vstack(blocks)
        blocks.append(_level_applies_note(d))
        if d.filter(pl.col(term).is_not_null()).is_empty():
            blocks.append(mo.md(f"_No fitted `{term}` in this selection._"))
        else:
            blocks.append(_chart(d, term, order, distance))
        notes = []
        unfitted = d.filter(pl.col("b_partner").is_null())
        if not unfitted.is_empty():
            notes.append(
                "**No fit** (the stage wrote NaN estimates: too few rows, a "
                "predictor that does not vary within the chambers, or "
                "collinearity): " + ", ".join(
                    f"{cell_type_label(c, colour_preset)} {lv} (n = "
                    + (f"{int(n):,}" if n is not None else "?") + ")"
                    for c, lv, n in unfitted.select(["channel", "level", "n"]).iter_rows()
                ) + "."
            )
        if "se_method" in d.columns:
            iid = d.filter(pl.col("se_method").fill_null("") == "chamber_fixed_effects_iid")
            if not iid.is_empty():
                notes.append(
                    "**iid interval** (`se_method` = `chamber_fixed_effects_iid`: "
                    "the group's rows come from one track, so no clustering was "
                    "possible and the interval is too narrow): " + ", ".join(
                        f"{cell_type_label(c, colour_preset)} {lv}"
                        for c, lv in iid.select(["channel", "level"]).iter_rows()
                    ) + "."
                )
        missing = [
            f"{cell_type_label(c, colour_preset)} {lv}"
            for c in sorted(d["channel"].unique().to_list())
            for lv in order
            if d.filter((pl.col("channel") == c) & (pl.col("level") == lv)).is_empty()
        ]
        if missing:
            notes.append(
                "**No row** (the stage wrote none: no chamber left after the "
                "gate, or no data): " + ", ".join(missing) + "."
            )
        notes.append(
            "*Hollow* marks `vif_unreliable` = 1 (the partner term's variance "
            "inflation ≥ 10): in a packed chamber partner and own fractions are "
            "nearly redundant, and the stage's documentation quotes only the "
            "sign of such a `b_partner`. `partner_significant` = 1 means the "
            "95% CI excludes zero, a descriptive flag."
        )
        # The gate's keys come from the sidebar scope's growth table; every
        # scope's table repeats the whole chamber's rows and
        # `cells_per_frame_median` (checked on one experiment: the same keys
        # and counts in all seven scopes), so they name the whole chamber's.
        _want = "" if split_select.value == "(unsplit)" else str(split_select.value)
        _picked = set(channel_multiselect.value)
        gone = sorted(
            {(p, c) for p, c, s in gtime_gated_out
             if str(s or "") == _want and c in _picked},
            key=lambda t: (str(t[0]).zfill(6), t[1]),
        )
        if gone:
            notes.append(
                "**Left out of these fits** by the sparse-cell / coupled / "
                "declared gate, as the sidebar names them (the stage applies the "
                "same rule; its record keeps only a hash of the threshold, so a "
                "table written under another threshold differs): " + ", ".join(
                    (position_name(p) if str(p).isdigit() else str(p))
                    + f" {cell_type_label(c, colour_preset)}" for p, c in gone
                ) + ". Each row's `n_positions` is the chambers that entered its fit."
            )
        blocks.append(mo.md("\n\n".join(notes)))
        blocks.append(mo.md(
            f"#### `partner_effect_{distance:g}um_whole_chamber.csv`, split "
            f"`{_split_name()}`"
        ))
        blocks.append(mo.ui.table(
            d.drop([c for c in ("split", "fluor", "level_shown") if c in d.columns]),
            selection=None,
        ))
        return mo.vstack(blocks)

    partner_effect_content = _partner_effect_tab()
    return (partner_effect_content,)


# ─── Tabs container ───────────────────────────────────────────────────────────
@app.cell(hide_code=True)
def _(mo):
    #: Which tab is open. This tabs cell depends on EVERY tab's content, so it
    #: re-runs on every control change anywhere in the notebook — and a rebuilt
    #: tabs element resets to its first tab, sending the reader back to Overview
    #: after each dropdown. The state survives the rebuild.
    get_tab, set_tab = mo.state("Overview")
    return get_tab, set_tab


@app.cell(hide_code=True)
def _(agreement_content, depth_content, get_tab, gtime_content, mo, partner_effect_content, set_tab, tab1_content, tab2_content, tab3_content, tab4_content, tab5_content, tab6_content, tab7_content, tab8_content, tab9_content, tab10_content, tab11_content):
    mo.ui.tabs({
        "Overview": tab1_content,
        "Growth Rate Distributions": tab2_content,
        "Growth over time": gtime_content,
        "Dose–response": tab3_content,
        "Rate agreement": agreement_content,
        "Spatial / Timepoint": tab4_content,
        "Individual Tracks": tab5_content,
        "Statistics": tab6_content,
        "Depth": depth_content,
        "Radius Correlation": tab7_content,
        "Partner Effect": partner_effect_content,
        "Single-Cell Physiology": tab8_content,
        "Interaction Model": tab10_content,
        "Lineage Selection": tab11_content,
        "Data Quality": tab9_content,
    }, value=get_tab(), on_change=set_tab, lazy=True)
    return


if __name__ == "__main__":
    app.run()
