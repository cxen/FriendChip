# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "altair",
#     "duckdb",
#     "marimo",
#     "numpy",
#     "plotly",
#     "polars",
#     "vl-convert-python",
# ]
# ///
# Inline PEP 723 metadata so this notebook is self-provisioning: FriendChip ships no
# `marimo` Pixi env, so marimo is expected to be a global tool (`uv tool install
# marimo`). Run it with --sandbox and uv builds an ephemeral env from the list above:
#
#     marimo edit --sandbox study_explore.py
#
# Any other marimo opens it too: run all cells, and the editor offers to install
# every package above that is missing.
#
# Keep this list in sync with the imports in the cells below — an import that is not
# listed here will fail under --sandbox even though it works in a fat local env.

import marimo

__generated_with = "0.24.2"
# Full width, like the other two templates: a chart set to width="container"
# only fills as much as the app gives it.
app = marimo.App(width="full")


@app.cell(hide_code=True)
def _():
    import marimo as mo
    return (mo,)


@app.cell(hide_code=True)
def _():
    from pathlib import Path

    import altair as alt
    import duckdb
    import numpy as np
    import polars as pl

    # Altair refuses a chart over 20,000 rows; a corpus time course passes that
    # (21,140 per-acquisition rows, 2026-12-01). Every panel is lazy, so only the
    # open one is serialised.
    alt.data_transformers.disable_max_rows()

    #: The same tables `_helpers/scope._get_channel_metadata` renders every
    #: FIGURE from (`PresetColoursHaveOneSourceTests` holds them to it).
    #: COLOUR FOLLOWS IDENTITY, never the fluorophore:
    #: here each organism's HUE is its ROLE's, read from the
    #: sheet through `channel_organisms.role` — purple the prototroph, yellow
    #: the auxotroph (the first by strain name when a pairing holds two),
    #: indigo the second auxotroph — whichever fluorophore carries it; a
    #: channel the sheet does not bind keeps the fluorophore's green/red. There
    #: used to be a scheme dropdown that put purple on GFP whatever the sheet
    #: said. Phase is the chamber average's grey, the runners'
    #: `PHASE_COLOUR`, never black (`PhaseIsDrawnAsTheRunnersDrawItTests`); its
    #: lower-case key is read only by `organism_palette` here.
    CHANNEL_COLORS = {
        "ProtAux": {"GFP": "#800080", "mCherry": "#B3B300", "phase": "#7F7F7F"},  # identity-door: parity copy of scope's preset colours
        "AuxProt": {"GFP": "#B3B300", "mCherry": "#800080", "phase": "#7F7F7F"},  # identity-door: parity copy of scope's preset colours
        "AuxAux": {"GFP": "#4D4DB3", "mCherry": "#B3B300", "phase": "#7F7F7F"},  # identity-door: parity copy of scope's preset colours
        "AuxAuxSwapped": {"GFP": "#B3B300", "mCherry": "#4D4DB3", "phase": "#7F7F7F"},  # identity-door: parity copy of scope's preset colours
        "default": {"GFP": "#00FF00", "mCherry": "#FF0000", "phase": "#7F7F7F"},  # identity-door: parity copy of scope's preset colours
    }


    #: What each table answers, in the order a reader wants them. A table absent from
    #: a given study is not an error — it means that analysis was not run there.
    TABLE_NOTES = {
        "experiments": "one row per acquisition: provenance, params, quality verdict",
        "growth_data": "per position x channel x split growth rate: the base measure",
        "growth_model_fits": "Greulich IC50* / rho (lambda0_star = lambda0*/lambda0) per channel, per replicate",
        "interaction_model_fits": "screening length l_s per (channel, level)",
        "interaction_model_emission": "donor emission scale across doses",
        "radius_correlations": "correlation-vs-radius sweep",
        "partner_fraction_bins": "growth per fixed partner-fraction bin at each condition's radius",
        "depth_correlations": "growth vs distance from the chamber opening",
        "single_cell_summary": "per-cell physiology summaries, by view",
        "single_cell_size_time": "cell length, area and width per position x frame, per split",
        "growth_distribution_chambers": "growth of one chamber's cells, whole chamber and each interface: median, windows, drawn or not",
        "growth_distribution_bins": "the same chambers' window counts at each growth rate, which the Growth spread tab draws",
        "lineage_selection": "Nozoe-Kussell-Wakamoto selection statistics",
        "channel_organisms": "which strain the SHEET declares on each channel, per acquisition",
        "factors": "long factor/level table: one GROUP BY works across a mixed study",
    }

    #: The ROOT scope — the rows of an experiment that was never split. It is a
    #: real selection with a real predicate (`is null or = ''`), not the absence
    #: of a selection, and it must never be compared to its own display string:
    #: `split = '(unsplit)'` matches nothing, in SQL or in polars.
    UNSPLIT = ""
    UNSPLIT_LABEL = "(unsplit)"
    return (
        CHANNEL_COLORS, Path, TABLE_NOTES, UNSPLIT, UNSPLIT_LABEL, alt, duckdb,
        np, pl,
    )


# ─── The package one view needs ───────────────────────────────────
@app.cell(hide_code=True)
def _():
    # Imported at the top of a cell, never inside a function: marimo offers to
    # install only what it sees a cell import. Guarded, so a marimo without it
    # loses the 3D correlation view and nothing else.
    try:
        import plotly.graph_objects as go
    except ImportError:
        go = None
    return (go,)


# ─── Ask for what is missing ──────────────────────────────────────
@app.cell(hide_code=True)
def _(mo):
    #: Packages every tab needs.
    REQUIRED_PACKAGES = ("altair", "duckdb", "numpy", "polars")
    #: Packages the notebook can open without: module -> (the name marimo turns
    #: into the package to install, the package). `vl_convert` is published as
    #: `vl-convert-python`; under its own name marimo would offer `vl-convert`,
    #: which does not exist.
    OPTIONAL_PACKAGES = {
        "vl_convert": ("vl_convert_python", "vl-convert-python"),
        "plotly": ("plotly", "plotly"),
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
    # One font slider per figure, made here so that the figure's
    # own cell can read it; each is handed to exactly one `figure()`.
    growth_font = font_slider()
    curve_font = font_slider()
    ic50_font = font_slider()
    iface_font = font_slider()
    ls_font = font_slider()
    pf_font = font_slider()
    depth_font = font_slider()
    profile_font = font_slider()
    length_font = font_slider()
    gtime_font = font_slider()
    radius_font = font_slider()
    canvas_font = font_slider()
    canvas_raw_font = font_slider()
    corr_radius_font = font_slider()
    corr_depth_font = font_slider()
    corr_3d_font = font_slider()
    spread_font = font_slider()
    return (
        canvas_font, canvas_raw_font, corr_3d_font, corr_depth_font,
        corr_radius_font, curve_font, depth_font, growth_font, gtime_font,
        ic50_font, iface_font, length_font, ls_font, pf_font, profile_font,
        radius_font, spread_font,
    )


@app.cell(hide_code=True)
def _(mo):
    _args = mo.cli_args()
    # RELATIVE by default, resolved against `mo.notebook_dir()` below. `growth_database`
    # installs this template INTO the study root it just wrote the .duckdb to, so the
    # notebook's own location IS that root — and the same study has a different absolute
    # path on every machine that mounts the share.
    #
    # Not displayed here: it lives in the sidebar with the rest of the controls.
    db_title = "Study root (or a .duckdb path)"
    db_input = mo.ui.text(
        value=_args.get("base-dir", "") or ".",
        label="",
        placeholder=". (the notebook's own directory)",
        full_width=True,
    )
    return db_input, db_title


@app.cell(hide_code=True)
def _(Path, db_input, duckdb, mo):
    def _resolve(raw: str) -> Path:
        """A study root, or the database file itself. `.` means "beside me"."""
        base = mo.notebook_dir() or Path.cwd()
        p = (base / (raw or ".")).resolve() if not Path(raw or ".").is_absolute() else Path(raw)
        return p if p.suffix == ".duckdb" else p / "growth_database.duckdb"

    db_path = _resolve(db_input.value.strip())
    con = None
    load_error = None
    if not db_path.exists():
        load_error = (
            f"`{db_path.name}` not found in `{db_path.parent}`. "
            "Run `friendchip growth-database --study <dir>` first."
        )
    else:
        try:
            con = duckdb.connect(str(db_path), read_only=True)
        except Exception as exc:  # noqa: BLE001 - boundary
            load_error = f"Could not open `{db_path}`: {exc}"
    return con, db_path, load_error


@app.cell(hide_code=True)
def _(con, db_path, load_error, mo, pl):
    if load_error:
        tables = pl.DataFrame()
        status = mo.md(f"⚠️ {load_error}")
    else:
        tables = pl.DataFrame(con.sql(
            "select table_name from information_schema.tables "
            "where table_schema='main' order by 1"
        ))
        status = mo.md(f"**{db_path}**: {tables.height} tables and views")
    table_names = set(tables["table_name"].to_list()) if tables.height else set()
    return status, table_names, tables


@app.cell(hide_code=True)
def _(con, level_name, pl, table_names):
    #: Queries that FAILED, as {sql: message}. A swallowed error is the whole
    #: reason this exists: the first version returned an empty frame on any
    #: exception, so two queries naming columns this schema does not have
    #: rendered as "that analysis was not run here" — a true-looking sentence
    #: about a defect. The empty frame still keeps a broken panel from taking
    #: its dependents down; what changed is that it is now REPORTED.
    query_errors: dict[str, str] = {}

    def q(sql: str) -> "pl.DataFrame":
        """Query, returning an EMPTY frame rather than raising — and recording why.

        `pl.DataFrame(con.sql(...))` rather than `con.execute(...).pl()`, for two
        reasons that are the same reason. `.pl()` routes through
        `pl.from_arrow`, which polars 1.x warns will return a **Series** instead
        of a DataFrame in 2.0 — the user hit that FutureWarning on their own
        machine — and it imports **pyarrow**, which is not in this notebook's PEP
        723 header, so a real `--sandbox` run would have failed outright. Handing
        the relation straight to the DataFrame constructor is what the warning
        asks for, states the output type, and needs no pyarrow at all.

        A study that did not run one analysis genuinely has no such table, and a
        cell that raises takes every cell depending on it with it. So a failure
        degrades to empty, and lands in `query_errors` so it can be told apart
        from an analysis that was simply never run.

        A ``level`` column read as text comes back spelt as the stages spell it
        (`level_name`: ``12`` for a stored ``12.0``), so every tab's ticks,
        legends and level pickers name one level one way.
        """
        if con is None:
            return pl.DataFrame()
        try:
            frame = pl.DataFrame(con.sql(sql))
        except Exception as exc:  # noqa: BLE001 - boundary
            query_errors[sql] = str(exc)
            return pl.DataFrame()
        if frame.schema.get("level") != pl.String:
            return frame
        names = {v: level_name(v) for v in frame["level"].drop_nulls().unique()}
        return frame.with_columns(pl.col("level").replace(names))

    def has(*names: str) -> bool:
        return all(n in table_names for n in names)

    def replicate_expr(alias: str = "e") -> str:
        """The acquisition, as SQL. Two instruments on one day are two replicates."""
        return (
            f"case when coalesce({alias}.microscope,'') = '' then {alias}.date "
            f"else {alias}.date || '_' || {alias}.microscope end"
        )

    #: The NAMED group — the level ABOVE the strain pair a corpus reader compares
    #: at (say "Prototroph + Auxotroph", or one named question). Written by
    #: `growth_database` since 2026-09-13; a database built before that has no
    #: such column, and a member that could not say leaves it blank. In both
    #: cases the pair stands in for its own group — the honest fallback, and it
    #: is NAMED in the Overview tab rather than silently applied.
    _exp_cols = (
        set(q(
            "select column_name from information_schema.columns "
            "where table_name = 'experiments'"
        ).get_column("column_name").to_list())
        if has("experiments") else set()
    )
    has_named_groups = "experiment_group" in _exp_cols
    #: `experiments.analysis_params_sha256`: the digest that says whether
    #: pooled replicates were analysed alike. A database built before it lacks the
    #: column; the Growth panel says so once, and nothing is checked.
    has_analysis_params = "analysis_params_sha256" in _exp_cols
    #: `experiments.dose_splits`: each acquisition's declared dose splits (a
    #: JSON list of split tokens), which the Split dropdown opens on. A database
    #: built before the column has no dose split known.
    has_dose_splits = "dose_splits" in _exp_cols
    #: `experiments.figure_colours`: the colours each acquisition's own figures
    #: use, as JSON text. A database built before it draws Phase grey.
    has_figure_colours = "figure_colours" in _exp_cols
    #: `experiments.stale_split_outputs`: what each build left out as
    #: an earlier run's split outputs. A database built before the column read
    #: them as rows; the Overview tab says so.
    has_stale_split_outputs = "stale_split_outputs" in _exp_cols
    #: `experiments.dose_factor`: the factor each acquisition binds to
    #: `analysis.factors.dose`, whose level `growth_data.cm` carries per position.
    #: A database built before it has neither, and the Growth panel then reads
    #: the grouping level as the dose, saying so.
    has_dose_factor = "dose_factor" in _exp_cols

    def _columns_of(table: str) -> set:
        """The columns a table actually has — a metric is only queried where it is."""
        if not has(table):
            return set()
        return set(q(
            "select column_name from information_schema.columns "
            f"where table_name = '{table}'"
        ).get_column("column_name").to_list())

    #: Which growth metrics each measure table carries. `growth_data` gained the
    #: biomass-weighted and cell-number columns in 2026-09:
    #: a database built before has none of them, and one built
    #: after holds NULL for a member analysed before. `interface_growth_data`
    #: carries the two reported rates only (`growth_radius_movies`).
    growth_columns = _columns_of("growth_data")

    def sheet_role_sql(alias: str) -> tuple[str, str, str]:
        """The sheet's role for a row's chamber on its channel, lower case:
        ``(role, paired, join)``.

        `cell_identity` answers per position, so a plate imaging the pair both
        ways round has a role at each chamber. A position it does not bind, and
        a database built before the table, takes the one role `channel_organisms`
        holds for the channel across the acquisition, if it holds one. ``role``
        is NULL where neither says. ``paired`` is whether the position has a
        prototroph and an auxotroph. ``join`` is empty where neither table is
        there, and cannot multiply rows.

        Args:
            alias: The table's alias; it carries `experiment_id`, `position` and
                `channel`.
        """
        said = []
        if {"experiment_id", "position", "channel", "identity_role"} <= (
            _columns_of("cell_identity")
        ):
            said.append(
                "select experiment_id, try_cast(position as double) as pos, channel, "
                "lower(trim(identity_role)) as bound, cast(null as varchar) as declared "
                "from cell_identity"
            )
        if has("channel_organisms", "growth_data"):
            said.append(
                "select o.experiment_id, p.pos, o.channel, cast(null as varchar) as bound, "
                "lower(trim(o.role)) as declared from channel_organisms o "
                "join (select distinct experiment_id, "
                "try_cast(position as double) as pos from growth_data) p "
                "using (experiment_id)"
            )
        if not said:
            return "cast(null as varchar)", "false", ""
        roles = (
            "select experiment_id, pos, channel, "
            "coalesce(max(nullif(bound, '')), max(nullif(declared, ''))) as role "
            f"from ({' union all by name '.join(said)}) group by 1, 2, 3"
        )
        return "sr.role", "coalesce(sr.paired, false)", (
            "left join (select *, bool_or(role = 'prototroph') over chamber "
            "and bool_or(role = 'auxotroph') over chamber as paired "
            f"from ({roles}) window chamber as (partition by experiment_id, pos)) sr "
            f"on sr.experiment_id = {alias}.experiment_id "
            f"and sr.channel = {alias}.channel "
            f"and sr.pos = try_cast({alias}.position as double)"
        )

    #: The interface rows every interface panel reads, as one relation with the shape
    #: the retired `interface_growth_data` table had:
    #: `interface_variant`, `distance_condition`, `scope` = chamber/interface,
    #: `radius_microns`, `split`. Since the warehouse carries every analysis scope
    #: they come straight from `growth_data`'s interface scopes (a copy of
    #: io.scopes.parse_scope):
    #:   - `interface` <- `interface_both_<R>um`: both cell types at the interface;
    #:   - `chamber_Prototroph_interface_Auxotroph` <- `interface_<R>um`, the
    #:     default scope, which already holds the prototroph's whole-chamber rows
    #:     beside the auxotroph's interface rows, selected per position. Named by
    #:     ROLE, each chamber's own (`sheet_role_sql`), so a plate imaging the
    #:     pair both ways round is one view with the rest. A position the sheet
    #:     does not pair stays out, and `mixed_plate_note` names it.
    #: Both families share one `distance_condition` per distance
    #: (`interface_<R>um`), so a radius offers both variants.
    #: A database built before the scopes reads its legacy table unchanged.
    if "scope" in growth_columns:
        _cols = ", ".join(
            f'g."{c}"' for c in sorted(growth_columns - {"scope", "split"})
        )
        _token = "regexp_extract(g.scope, '^interface_(?:both_)?([0-9]+(?:p[0-9]+)?)um$', 1)"  # scope-door-exempt: template copy
        _radius = f"try_cast(replace({_token}, 'p', '.') as double)"
        _condition = f"'interface_' || {_token} || 'um'"  # scope-door-exempt: template copy
        _both_scope = "g.scope like 'interface\\_both\\_%' escape '\\'"  # scope-door-exempt: template copy
        _default_scope = (
            "g.scope like 'interface\\_%' escape '\\' "  # scope-door-exempt: template copy
            f"and not ({_both_scope})"
        )
        _parts = [
            f"select {_cols}, g.split_label as split, 'interface' as interface_variant, "
            f"{_condition} as distance_condition, 'interface' as scope, "
            f"{_radius} as radius_microns "
            f"from growth_data g where {_both_scope} and {_token} <> ''"
        ]
        _role, _paired, _role_join = sheet_role_sql("g")
        if _role_join:
            _parts.append(
                f"select {_cols}, g.split_label as split, "
                "'chamber_Prototroph_interface_Auxotroph' as interface_variant, "
                f"{_condition} as distance_condition, "
                f"case when {_role} = 'prototroph' then 'chamber' else 'interface' end "
                f"as scope, {_radius} as radius_microns "
                f"from growth_data g {_role_join} "
                f"where {_default_scope} and {_token} <> '' and {_paired} "
                f"and {_role} in ('prototroph', 'auxotroph')"
            )
        iface_source = "(" + " union all by name ".join(_parts) + ")"
        iface_columns = growth_columns
    elif has("interface_growth_data"):
        iface_source = "interface_growth_data"
        iface_columns = _columns_of("interface_growth_data")
    else:
        iface_source, iface_columns = None, set()

    def whole_sql(alias: str, table: str) -> str:
        """A filter to the whole chamber's rows where the table carries scopes.

        A database built since the warehouse ingested every scope
        holds every analysis scope's rows under `scope`; pooling them would count
        every interface window twice. This reader shows the whole chamber (the
        interface panels read the scope rows).
        A database built before has no column, and every row is the whole
        chamber's.
        """
        if "scope" in _columns_of(table):
            return f"{alias}.scope = 'whole_chamber'"  # scope-door-exempt: template copy
        return "true"

    # Both bound before the functions that read them: the kernel drops a private
    # name a function reads before it is bound.
    def _has_identities() -> bool:
        return {"experiment_id", "position", "channel", "identity_label"} <= (
            _columns_of("cell_identity")
        )

    def _mixed_chambers() -> str:
        """Every chamber of a channel holding more than one cell type, with its
        group: a subquery of one row per (experiment, position, channel)."""
        bound = (
            "(select experiment_id, channel, try_cast(position as double) as pos, "
            "min(trim(identity_label)) as label from cell_identity "
            "where trim(coalesce(identity_label, '')) <> '' group by 1, 2, 3)"
        )
        token = (
            "coalesce(nullif(trim(regexp_replace(b.label, '[^0-9A-Za-z]+', '_', 'g'), "
            "'_'), ''), 'unnamed')"
        )
        return (
            f"(select b.*, b.channel || '-' || {token} as cell_group "
            f"from {bound} b join (select experiment_id, channel from {bound} "
            "group by 1, 2 having count(distinct label) > 1) m "
            "using (experiment_id, channel))"
        )

    def cell_group_sql(alias: str, channel: str = "") -> tuple[str, str]:
        """The cell type a row's chamber holds on its channel: ``(group, join)``.

        On a plate imaging the pair both ways round one channel holds two cell
        types, and a table keyed by channel and position (`growth_data` and the
        radius tables) names only the channel. The group is the stages' own, a
        copy of `_helpers.mixed_channels` and `cell_type_token`: the channel,
        or ``<channel>-<cell type>`` where `cell_identity` binds that channel to
        more than one cell type across the experiment's positions. Selected
        ``as cell_group``, it is what `by_cell_group` reads. Without the table,
        or with no row for the position, the group is the channel.

        Args:
            alias: The table's alias; it carries `experiment_id`, `position` and
                `channel`. The join cannot multiply its rows.
            channel: The channel as `named_channel_sql` gives it, for a table
                that may name the group instead; its join comes first.
        """
        if not _has_identities():
            return f"{alias}.channel", ""
        # A group the stage wrote stands: it is what the row was computed for.
        named = f"nullif({alias}.channel, {channel})" if channel else "null"
        return f"coalesce({named}, cg.cell_group, {alias}.channel)", (
            f"left join {_mixed_chambers()} cg "
            f"on cg.experiment_id = {alias}.experiment_id "
            f"and cg.channel = {channel or f'{alias}.channel'} "
            f"and cg.pos = try_cast({alias}.position as double)"
        )

    def named_channel_sql(alias: str) -> tuple[str, str]:
        """The channel a row's cells are on, where the table may name the group:
        ``(channel, join)``.

        The stages that pool a level (`growth_model`, `growth_depth_analysis`,
        `interaction_model`, `single_cell_analysis`) write ``<channel>-<cell
        type>`` in the channel column itself on a plate mixing orientations.
        This is that row's channel; its own name is the group, so the table's
        ``channel`` is selected ``as cell_group`` beside it. Any other name is
        its own channel.

        Args:
            alias: The table's alias; it carries `experiment_id` and `channel`.
        """
        if not _has_identities():
            return f"{alias}.channel", ""
        return f"coalesce(nc.channel, {alias}.channel)", (
            "left join (select distinct experiment_id, channel, cell_group "
            f"from {_mixed_chambers()}) nc "
            f"on nc.experiment_id = {alias}.experiment_id "
            f"and nc.cell_group = {alias}.channel"
        )

    def group_expr(alias: str = "e") -> str:
        """The named group, as SQL — the pair name where none is recorded."""
        if has_named_groups:
            return (
                f"coalesce(nullif({alias}.experiment_group, ''), "
                f"{alias}.strain_condition)"
            )
        return f"{alias}.strain_condition"

    #: Which ORGANISM the sheet declares on each channel — the dimension table
    #: `growth_database` writes from `channel_strains`/`channel_roles`. A
    #: database built before 2026-09-20 has no such table, and then every
    #: organism reads "unknown strain" rather than being guessed from the
    #: pairing folder's name. `has()` gates it, so a missing table
    #: is not a failed query.
    channel_organisms = q(
        "select experiment_id, strain_condition, channel, organism, role "
        "from channel_organisms"
    ) if has("channel_organisms") else pl.DataFrame()
    #: The stored Greulich fits' columns. `half_inhibition_dose` and
    #: its own extrapolation flag are newer than the table: a
    #: database built before has neither, and a member fitted before holds NULL.
    fit_columns = _columns_of("growth_model_fits")
    #: Whether a chamber's cell type can be read at all: without `cell_identity`
    #: a channel holding two reads as the channel (`cell_group_sql`).
    has_cell_identity = _has_identities()
    return (
        cell_group_sql, channel_organisms, fit_columns, group_expr, growth_columns, has,
        has_analysis_params, has_cell_identity, has_dose_factor, has_dose_splits,
        has_figure_colours, has_named_groups,
        has_stale_split_outputs, iface_columns, iface_source, named_channel_sql, q,
        query_errors, replicate_expr, sheet_role_sql, whole_sql,
    )


@app.cell(hide_code=True)
def _(CHANNEL_COLORS, alt, channel_organisms, growth_columns, mo, pl):
    # figure-door: helper cell, its charts are shown by their panels
    #: What the colours follow, said once in the sidebar where the scheme
    #: dropdown used to be.
    colour_binding_note = mo.md(
        "_Colours follow each organism's cell type from its sample sheet "
        "(`channel_organisms.role`): prototroph purple, auxotroph yellow, a "
        "pairing's second auxotroph (by strain name) indigo; a channel whose "
        "role is not declared keeps its fluorophore's green / red. A label-free "
        "experiment's Phase keeps the colour of its own figures. Shades tell "
        "organisms of one cell type apart._"
    )
    #: The two growth trajectories every runner emits. Hardcoding one here was
    #: the gap against `unified_explore.py`, which has offered the choice since
    #: the signed metric existed: positive-only drops the dying-auxotroph signal,
    #: which is a real part of what these experiments measure.
    #: The biomass-weighted and cell-number rates sit
    #: beside the two reported trajectories as checks, never replacements; the
    #: reported ones come first and stay the default. The same choice, in the
    #: same words, as the other two explorers (`GrowthMetricOptionsTests`). An
    #: option whose column this database's `growth_data` lacks is not offered.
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
    _offered = (
        {k: v for k, v in _GROWTH_METRICS.items() if v in growth_columns}
        if growth_columns else {}
    ) or dict(list(_GROWTH_METRICS.items())[:2])
    metric_title = "Growth metric"
    metric_select = mo.ui.dropdown(
        options=_offered,
        value=next(iter(_offered)),
        label="",
    )

    #: The `growth_model_fits.model_metric` token per growth-data column. The
    #: runner fits the two reported rates and, as a SECOND fit, their
    #: biomass-weighted twins (`greulich_model_results_<t>_biomass_weighted`).
    #: The cell-number and whole-channel rates have NO runner fit (user
    #: decision): they are absent here on purpose, so `metric_token`
    #: returns None and the fit panels say so instead of querying a token that
    #: matches nothing.
    _STORED_FIT_TOKENS = {
        "growth_rate": "positive_only",
        "growth_rate_all_windows": "all_windows",
        "growth_rate_biomass_weighted_positive_only": "positive_only_biomass_weighted",
        "growth_rate_biomass_weighted_all_windows": "all_windows_biomass_weighted",
    }

    def metric_token() -> str | None:
        """The chosen metric as the FILENAME token a stored fit is keyed by.

        `growth_model_fits.model_metric` stores the token (`positive_only`), the
        measure tables store the data COLUMN (`growth_rate`). A reader that
        conflates the two selects nothing; one that skips the mapping entirely
        plots both metrics on one axis. None when `growth_model`
        fits no model on the metric at all.
        """
        return _STORED_FIT_TOKENS.get(metric_select.value)

    def no_stored_fit_note() -> str:
        """What a fit panel says for a metric the stage never fits."""
        return (
            f"_**No `growth_model` fit exists for `{metric_select.value}`**: the "
            "stage fits the two reported rates and their biomass-weighted twins "
            "only, so there is no stored Greulich verdict to show for this metric._"
        )

    def whole_chamber_only_note() -> str:
        """What a panel of interface rows says for a rate that has none there; ""
        for any other metric.

        The cell-number rate and the whole-channel biomass rate need every cell of
        the chamber, so `growth_analysis` writes neither for an interface scope: no
        re-run and no rebuild fills them.
        """
        if metric_select.value not in (
            "growth_rate_cell_number_all_windows",
            "growth_rate_biomass_weighted_whole_channel",
        ):
            return ""
        return (
            f"⚠️ _`{metric_select.value}` needs every cell of the chamber, so it "
            "exists for the whole chamber only. Set **Cells within** to the whole "
            "chamber and read it in the Growth tab, or choose another growth metric._"
        )

    normalise_toggle = mo.ui.checkbox(
        value=False, label="Normalise to each replicate's own dose-0 mean",
    )
    points_toggle = mo.ui.checkbox(
        value=False, label="Show individual position points",
    )
    #: The faint per-acquisition traces are the reason a corpus database is worth
    #: building, so they are on by default — but with 27 experiments on one
    #: axis they bury the means they support, and the means are now the
    #: per-organism quantity a reader compares.
    replicates_toggle = mo.ui.checkbox(
        value=True, label="Show individual replicate traces",
    )

    #: A level can be a medium PACK ("M9 + glucose + …"): one long tick that
    #: truncates away the part distinguishing it from its neighbour. `split`
    #: wraps on the pack separator " + " — space-plus-space, never a bare "+",
    #: which is legitimate inside a medium name.
    #: Private so nothing outside `level_x` can name the field — the door is
    #: only a door if there is no way around it.
    _LEVEL_FIELD = "level:N"
    _LEVEL_AXIS = {
        "labelAngle": -30,
        "labelLimit": 400,
        "labelExpr": "split(datum.label, ' + ')",
    }

    def level_x(title="Level", **kwargs):
        """The x encoding for a grouping level — the ONLY way to build one.

        A categorical level encoded `:Q` is the coercion that empties the plot,
        so it is `:N` here always. Every layer sharing an x scale must come from
        this door: a layered chart merges its layers' x scales, so one sibling
        built as a bare `alt.X(...)` reverts the whole chart's ticks.
        """
        kwargs.setdefault("axis", alt.Axis(**_LEVEL_AXIS))
        return alt.X(_LEVEL_FIELD, title=title, **kwargs)

    #: THE ORGANISM. A channel names a fluorophore, and the same fluorophore
    #: carries one strain in one pair and a different strain in another — so a
    #: mean "over GFP" across pairs would average two different organisms into
    #: one line.
    #:
    #: It comes from the SHEET, through the warehouse's `channel_organisms`
    #: table — the species cell spells the fluorophore into each strain name, so
    #: which organism sits on which channel is declared. This used to parse the
    #: pairing folder's `<GFP strain>+<mCherry strain>_…` name and assign the
    #: first part to GFP and the second to mCherry: an order no folder promises,
    #: which names the wrong organism on a reversed pair and pools distinct
    #: organisms under a bare "GFP" on a folder that is not a pairing — the same
    #: hardcoded role<->fluorophore assumption that reading roles from the sheet
    #: retired.
    #:
    #: A database built before that table, or an experiment whose sheet does not
    #: say, gets `<channel> (unknown strain)` on a fluorescence channel (a
    #: label-free one keeps its name) — which is what is true. It is NOT
    #: back-filled from the folder: a wrong name is worse than an absent one,
    #: because it reads as a measurement of the wrong strain.
    _ORGANISM_BY_KEY = {
        (str(r["experiment_id"]), str(r["channel"])): str(r["organism"])
        for r in (channel_organisms.iter_rows(named=True)
                  if channel_organisms is not None
                  and not channel_organisms.is_empty() else [])
    }
    #: The same, keyed on the configuration — the measure tables carry
    #: `strain_condition` but not always `experiment_id`.
    _ORGANISM_BY_COND: dict[tuple[str, str], str] = {}
    for _r in (channel_organisms.iter_rows(named=True)
               if channel_organisms is not None
               and not channel_organisms.is_empty() else []):
        _k = (str(_r["strain_condition"]), str(_r["channel"]))
        _seen = _ORGANISM_BY_COND.get(_k)
        # Two acquisitions of one configuration that declare DIFFERENT strains
        # on a channel are not one organism; the disagreement is named, not
        # resolved to whichever row came first.
        _ORGANISM_BY_COND[_k] = (
            str(_r["organism"]) if _seen is None or _seen == str(_r["organism"])
            else f"{_r['channel']} (conflicting declarations)"
        )

    #: THE CELL TYPE — the sheet's trophic role on each channel, the axis the
    #: sidebar filters by. A fluorophore is not a role: a two-auxotroph pairing
    #: already carries an auxotroph on GFP, and a Prototroph-mCherry / Auxotroph-GFP
    #: pairing makes "mCherry" mean the prototroph. Same
    #: source and the same rules as the organism: keyed per acquisition, then
    #: per configuration, a disagreement named rather than resolved, an
    #: undeclared channel said to be undeclared — never guessed from its colour.
    _ROLE_BY_KEY = {
        (str(r["experiment_id"]), str(r["channel"])): str(r["role"] or "")
        for r in (channel_organisms.iter_rows(named=True)
                  if channel_organisms is not None
                  and not channel_organisms.is_empty() else [])
        if r.get("role")
    }
    _ROLE_BY_COND: dict[tuple[str, str], str] = {}
    for _r in (channel_organisms.iter_rows(named=True)
               if channel_organisms is not None
               and not channel_organisms.is_empty() else []):
        if not _r.get("role"):
            continue
        _k = (str(_r["strain_condition"]), str(_r["channel"]))
        _seen = _ROLE_BY_COND.get(_k)
        _ROLE_BY_COND[_k] = (
            str(_r["role"]) if _seen is None or _seen.lower() == str(_r["role"]).lower()
            else "\0conflict"
        )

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

    def role_of(strain_condition, channel, experiment_id=None) -> str:
        """The cell type a row belongs to: the sheet's role (`Prototroph`,
        `Auxotroph`), `Phase (label-free)`, and otherwise the runners' rule
        (`factors.cell_type_of`): ``<channel> (role not declared)`` on a
        fluorescence channel, its own name on any other (DIC, Brightfield)."""
        ch = str(channel or "")
        if ch.lower() == "phase":
            return "Phase (label-free)"
        role = None
        if experiment_id is not None:
            role = _ROLE_BY_KEY.get((str(experiment_id), ch))
        if not role:
            role = _ROLE_BY_COND.get((str(strain_condition or ""), ch))
        if role == "\0conflict":
            return f"{ch} (conflicting roles)"
        if role:
            return role.strip().capitalize()
        return f"{ch} (role not declared)" if is_fluor_channel(ch) else ch

    def organism_of(strain_condition, channel, experiment_id=None) -> str:
        ch = str(channel or "")
        if ch.lower() == "phase":
            return "phase"
        if experiment_id is not None:
            named = _ORGANISM_BY_KEY.get((str(experiment_id), ch))
            if named:
                return named
        named = _ORGANISM_BY_COND.get((str(strain_condition or ""), ch))
        if named:
            return named
        # A label-free channel (DIC, Brightfield) holds no strain label, so it
        # keeps its name, as `role_of` does.
        return f"{ch} (unknown strain)" if is_fluor_channel(ch) else ch

    def with_organism(df):
        """Add `organism` and `role` (and keep `channel`) to any frame naming
        both keys, each cell type of a mixed channel under its own
        (`by_cell_group`)."""
        if df is None or df.is_empty():
            return df
        if "strain_condition" not in df.columns or "channel" not in df.columns:
            return df
        keys = ["strain_condition", "channel"] + (
            ["experiment_id"] if "experiment_id" in df.columns else []
        )
        for col, of in (("organism", organism_of), ("role", role_of)):
            if col in df.columns:
                continue
            df = df.with_columns(
                pl.struct(keys)
                .map_elements(
                    lambda r, of=of: of(
                        r["strain_condition"], r["channel"], r.get("experiment_id")
                    ),
                    return_dtype=pl.String,
                )
                .alias(col)
            )
        return by_cell_group(df)

    def by_cell_group(df):
        """``df`` with the cell type the stage grouped by as its `organism` and
        `role`, where one channel holds two.

        On a plate mixing orientations the sheet gives such a channel no single
        strain or role, so every row of it reads one organism; the stage's own
        group (`<channel>-<cell type>`, the `cell_group` column) tells them
        apart, and they never share a mean, a line or a violin. Every other row,
        and a table without the column, is unchanged. Applied by `with_organism`,
        so before the sidebar's Cell types are read.

        Args:
            df: Rows carrying `channel`, `organism` and `role`.
        """
        if df is None or df.is_empty() or "cell_group" not in df.columns:
            return df
        own = pl.col("cell_group") != pl.col("channel")
        return df.with_columns(
            pl.when(own).then(pl.col("cell_group"))
            .otherwise(pl.col("organism")).alias("organism"),
            pl.when(own).then(pl.col("cell_group").str.strip_prefix(
                pl.concat_str([pl.col("channel"), pl.lit("-")])))
            .otherwise(pl.col("role")).alias("role"),
        )

    def _shade(hex_colour: str, t: float) -> str:
        """Mix towards white (t > 0) or black (t < 0); t in [-1, 1]."""
        h = hex_colour.lstrip("#")
        rgb = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
        target = 255 if t > 0 else 0
        a = abs(t)
        return "#" + "".join(f"{round(c * (1 - a) + target * a):02x}" for c in rgb)

    #: One shade per organism, staying in its ROLE's hue family: the role is
    #: the identity a reader recognises at a glance (purple = the prototroph,
    #: whichever fluorophore carries it), and the shade tells two strains of
    #: one role apart.
    _SHADE_STEPS = (0.0, -0.35, 0.4, -0.6, 0.65, -0.8, 0.8)
    #: A copy of `_helpers/scope.CULTURE_COLOURS` (the Culture-type -> colour
    #: table; a template cannot import it), held to it by
    #: `CultureColoursHaveOneSourceTests`. Keyed by ROLE, never by a channel.
    _ROLE_HUES = {
        "prototroph": "#800080",
        "auxotroph": "#B3B300",
        "auxotroph 2": "#4D4DB3",
    }

    #: THE SECOND AUXOTROPH, for colour only: within one configuration whose
    #: sheet declares two auxotroph channels, the organism whose name sorts
    #: second (case-insensitively) is indigo — the runners' `AuxAux` /
    #: `AuxAuxSwapped` rule (`colour_preset_for_roles`), applied by strain, not
    #: by channel. The Cell types control still offers one "Auxotroph".
    _AUX_BY_COND: dict[str, dict[str, str]] = {}
    for _r in (channel_organisms.iter_rows(named=True)
               if channel_organisms is not None
               and not channel_organisms.is_empty() else []):
        if str(_r.get("role") or "").strip().lower() == "auxotroph":
            _AUX_BY_COND.setdefault(str(_r["strain_condition"]), {})[
                str(_r["channel"])
            ] = str(_r["organism"])
    #: The sheet's role per (organism, channel), for a frame that carries no
    #: `role` column of its own.
    _ROLE_BY_ORG: dict[tuple[str, str], str] = {}
    for _r in (channel_organisms.iter_rows(named=True)
               if channel_organisms is not None
               and not channel_organisms.is_empty() else []):
        if _r.get("role"):
            _ROLE_BY_ORG.setdefault(
                (str(_r["organism"]), str(_r["channel"])), str(_r["role"])
            )
    _SECOND_AUX: set[tuple[str, str]] = set()
    for _cond, _by_ch in _AUX_BY_COND.items():
        if len(_by_ch) >= 2:
            _ordered = sorted(_by_ch.items(), key=lambda kv: (kv[1].lower(), kv[0]))
            _SECOND_AUX |= {(_by_ch[_c], _c) for _c, _ in _ordered[1:]}

    def colour_role(organism, channel, role) -> str:
        """The hue family of one (organism, channel): its role, with a
        pairing's second auxotroph apart; `""` when the role is not declared."""
        # A mixed plate's group names its cell type as a token (`by_cell_group`):
        # the stages' two-auxotroph labels read `Auxotroph_1` / `Auxotroph_2`
        # there, the first by strain name yellow and the second indigo, as the
        # runners' `AuxAux` preset draws them.
        role = " ".join(str(
            role or _ROLE_BY_ORG.get((str(organism), str(channel))) or ""
        ).replace("_", " ").split()).lower()
        role = "auxotroph" if role == "auxotroph 1" else role
        if str(channel or "").lower() == "phase":
            return "phase"
        if role == "auxotroph" and (str(organism), str(channel)) in _SECOND_AUX:
            return "auxotroph 2"
        # A Culture word with no hue falls back to its fluorophore's colour
        # (the user's rule) — a data value, not a config choice.
        return role if _ROLE_HUES.get(role) else ""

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

    def organism_palette(df, recorded, title="Organism"):
        """The organism colour encoding — legend per organism, hue per ROLE
        (`colour_role`), shade per organism within it. ``recorded`` holds the
        colours the members' own figures use (``{lower-cased channel: colour}``),
        which come first. The panels call it through `organism_color`."""
        cols = ["organism", "channel"] + (
            ["role"] if df is not None and "role" in df.columns else []
        )
        rows = (
            sorted({tuple(str(v) for v in r) for r in df.select(cols).iter_rows()})
            if df is not None and not df.is_empty()
            and "organism" in df.columns and "channel" in df.columns else []
        )
        domain, rng = [], []
        seen: dict[str, int] = {}
        for row in rows:
            org, ch = row[0], row[1]
            if org in domain:
                continue
            fam = colour_role(org, ch, row[2] if len(row) > 2 else "")
            base = recorded.get(ch.lower()) or (
                CHANNEL_COLORS["default"]["phase"] if fam == "phase"
                else _ROLE_HUES.get(fam)
                or CHANNEL_COLORS["default"].get(ch)
                or fluorophore_colour(ch)
            )
            k = seen.get(base, 0)
            seen[base] = k + 1
            domain.append(org)
            rng.append(_shade(base, _SHADE_STEPS[k % len(_SHADE_STEPS)]))
        return alt.Color(
            "organism:N", title=title, scale=alt.Scale(domain=domain, range=rng),
        )
    #: INTERACTIVITY, one door. `legend_toggle(field)` is a
    #: legend-bound point selection: click an entry to isolate it, shift-click to
    #: add more, click the background to reset. `fade(sel, on)` is the opacity a
    #: layer takes under it, and `live(chart)` binds the scales so the wheel
    #: zooms and a drag pans (double-click resets). Boxplots cannot take an
    #: opacity encoding, so they FILTER on the selection instead — same click,
    #: the deselected boxes disappear rather than fade.
    def legend_toggle(field="organism"):
        return alt.selection_point(fields=[field], bind="legend")

    def fade(sel, on=1.0, off=0.06):
        return alt.condition(sel, alt.value(on), alt.value(off))

    def live(chart, sel=None):
        chart = chart.add_params(sel) if sel is not None else chart
        return chart.interactive()

    def live_boxplot(df, sel, *, x, y, color, size=14):
        """A boxplot that honours a legend selection.

        A boxplot is a COMPOSITE mark, and Vega-Lite expands it into layers
        that cannot carry a selection: `add_params` on it compiles to
        "Unrecognized signal name" (dropped) and, under a facet, "Duplicate
        signal name" (copied into every sub-layer) — either way the panel
        renders nothing (measured 2026-09-13). So the selection is anchored
        on an invisible point layer beneath the boxes, and the boxes FILTER on
        it. Returns a layered chart; facet it afterwards if you need columns.
        """
        # `size=0`, not `opacity=0`: the legend is drawn from this layer too,
        # and an opacity-0 mark gives opacity-0 swatches — a legend of blanks.
        anchor = (
            alt.Chart(df).mark_point(size=0)
            .encode(x=x, y=y, color=color).add_params(sel)
        )
        boxes = (
            alt.Chart(df).mark_boxplot(size=size)
            .encode(x=x, y=y, color=color).transform_filter(sel)
        )
        return alt.layer(anchor, boxes).interactive()

    return (
        colour_binding_note, fade, fluorophore_colour, legend_toggle,
        level_x, live, live_boxplot,
        metric_select, metric_title, metric_token, no_stored_fit_note,
        whole_chamber_only_note,
        normalise_toggle, organism_palette, points_toggle, replicates_toggle,
        role_of, with_organism,
    )


@app.cell(hide_code=True)
def _(
    cell_group_sql, group_expr, has, has_dose_splits, q, replicate_expr, whole_sql,
):
    #: WHO is in this database, at the granularity every panel groups by.
    roster = q(
        "select " + replicate_expr("e") + " as replicate, "
        + group_expr("e") + " as experiment_group, e.strain_condition, "
        "e.date, e.microscope, e.dq_trustworthy, e.n_positions "
        "from experiments e order by experiment_group, e.strain_condition, e.date"
    ) if has("experiments") else None
    #: What each configuration actually holds — the splits and channels a
    #: selection can offer. Listing the UNION over the whole database would
    #: offer, and could open on, a split the chosen experiments never had, and
    #: every panel would then draw nothing with no message saying why.
    #: `cell_group` is the cell type of a channel holding two (`cell_group_sql`).
    _group, _group_join = cell_group_sql("g")
    scope_df = q(
        "select distinct e.strain_condition, g.split_label, g.channel, "
        f"{_group} as cell_group "
        "from growth_data g join experiments e using (experiment_id) "
        f"{_group_join} where {whole_sql('g', 'growth_data')}"
    ) if has("growth_data", "experiments") else None
    #: Each configuration's declared dose splits, for the Split dropdown's
    #: default. None when the database predates the column.
    dose_df = q(
        "select distinct strain_condition, dose_splits from experiments"
    ) if has_dose_splits and has("experiments") else None
    return dose_df, roster, scope_df


@app.cell(hide_code=True)
def _(mo, roster):
    #: THE GROUP — the level above the strain pair. A database holding many
    #: pairs and a few question folders is read group first: "every
    #: Prototroph + Auxotroph pairing", or one named question, before one pair.
    #: Counts in the label so a group of one is visibly one.
    _rows = (
        list(roster.iter_rows(named=True))
        if roster is not None and not roster.is_empty() else []
    )
    _n_by_group: dict[str, int] = {}
    for _r in _rows:
        _g = str(_r["experiment_group"] or "")
        if _g:
            _n_by_group[_g] = _n_by_group.get(_g, 0) + 1
    _groups = sorted(_n_by_group, key=lambda g: (-_n_by_group[g], g))
    group_title = f"Experiment groups ({len(_groups)} in this database)"
    group_multiselect = mo.ui.multiselect(
        options={f"{g}  ({_n_by_group[g]})": g for g in _groups},
        # The largest group first: that is the one a corpus reader opens for.
        value=[f"{_groups[0]}  ({_n_by_group[_groups[0]]})"] if _groups else [],
        label="",
    )
    return group_multiselect, group_title


@app.cell(hide_code=True)
def _(group_multiselect, mo, roster):
    #: THE SELECTION — a MULTIselect, not a chooser.
    #:
    #: The point of putting many experiments across several strain pairs in one
    #: database is to COMPARE them. A control that admits one configuration at a time
    #: turns that database into thirteen separate ones with extra steps, and a
    #: panel that then shows their pooled mean answers a question nobody asked:
    #: the mean of two different auxotrophs is not a quantity. So conditions are selected
    #: together and drawn apart — `compare_by` below decides what separates them,
    #: and nothing here collapses unless you ask it to. Narrowed to the chosen
    #: groups, and every configuration in them is selected by default: the group
    #: IS the comparison.
    _chosen_groups = set(group_multiselect.value)
    _n_by_cond: dict[str, int] = {}
    for _r in (roster.iter_rows(named=True)
               if roster is not None and not roster.is_empty() else []):
        if str(_r["experiment_group"] or "") in _chosen_groups:
            _c = str(_r["strain_condition"])
            _n_by_cond[_c] = _n_by_cond.get(_c, 0) + 1
    _conds = sorted(_n_by_cond)
    condition_title = f"Experiment configurations ({len(_conds)} in the chosen groups)"
    condition_multiselect = mo.ui.multiselect(
        options={f"{c}  ({_n_by_cond[c]})": c for c in _conds},
        value=[f"{c}  ({_n_by_cond[c]})" for c in _conds],
        label="",
    )
    return condition_multiselect, condition_title


@app.cell(hide_code=True)
def _(condition_multiselect, has, has_figure_colours, organism_palette, q):
    # figure-door: helper cell, its charts are shown by their panels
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

    #: THE COLOURS THE MEMBERS' OWN FIGURES USE, over the chosen configurations:
    #: a label-free experiment's Phase is its cells, never the chamber average's
    #: grey. Only a member with growth rows on a channel has a say in its colour.
    _chosen = set(condition_multiselect.value)
    recorded_colours, recorded_colours_note = recorded_group_colours(
        (r["channel"], r["channel"], r["figure_colours"])
        for r in q(
            "select distinct e.strain_condition, g.channel, e.figure_colours "
            "from experiments e join growth_data g using (experiment_id)"
        ).iter_rows(named=True)
        if str(r["strain_condition"]) in _chosen
    ) if has_figure_colours and has("growth_data") else ({}, "")

    def organism_color(df, title="Organism"):
        """The organism colour encoding every panel draws with: `organism_palette`
        under the chosen configurations' recorded colours."""
        return organism_palette(
            df, {ch.lower(): c for ch, c in recorded_colours.items()}, title
        )

    return organism_color, recorded_colours_note


@app.cell(hide_code=True)
def _(
    UNSPLIT, UNSPLIT_LABEL, condition_multiselect, dose_df, mo, roster,
    scope_df, with_organism,
):
    _chosen = set(condition_multiselect.value)
    _reps = sorted({
        str(r["replicate"]) for r in
        (roster.iter_rows(named=True) if roster is not None and not roster.is_empty()
         else [])
        if str(r["strain_condition"]) in _chosen
    })
    replicate_title = f"Replicates ({len(_reps)} in the chosen configurations)"
    replicate_multiselect = mo.ui.multiselect(
        options=_reps, value=_reps, label="",
    )
    # Splits and channels the chosen configurations ACTUALLY hold — see `scope_df`.
    _in_scope = (
        scope_df.filter(scope_df["strain_condition"].is_in(list(_chosen)))
        if scope_df is not None and not scope_df.is_empty() else None
    )
    #: CELL TYPES, not channels: the options are the sheet's roles on the
    #: channels the chosen configurations hold (`with_organism`), so "Auxotroph" is
    #: the auxotroph whichever fluorophore carries it. `role_channels` maps each
    #: role back to the channels that carry it here, for a frame `sel` cannot
    #: give a role (no `strain_condition`).
    role_channels: dict[str, set[str]] = {}
    for _r in (
        with_organism(_in_scope).iter_rows(named=True)
        if _in_scope is not None and not _in_scope.is_empty() else []
    ):
        if _r["channel"]:
            role_channels.setdefault(str(_r["role"]), set()).add(str(_r["channel"]))
    _ORDER = {"Prototroph": 0, "Auxotroph": 1}
    _roles = sorted(role_channels, key=lambda r: (_ORDER.get(r, 2), r))
    celltype_title = "Cell types"
    celltype_multiselect = mo.ui.multiselect(
        options=_roles, value=_roles, label="",
    )
    #: An UNSPLIT experiment writes no split token: `growth_analysis` leaves
    #: `split_label` None and `growth_database._path_tags` returns None for
    #: every derived table. So "(unsplit)" is a real scope, not the absence of
    #: one, and it needs a VALUE — `UNSPLIT` — that the predicate below maps to
    #: `is null or = ''`. It used to be a display string compared directly to
    #: the column, which matches no row in SQL or polars: every unsplit row was
    #: dropped, and in a database holding both kinds the option was not even
    #: offered.
    _raw_splits = (_in_scope.get_column("split_label").to_list()
                   if _in_scope is not None else [])
    _splits = sorted({str(s) for s in _raw_splits if s})
    _has_unsplit = any(s is None or str(s) == "" for s in _raw_splits)
    _opts = {s: s for s in _splits}
    if _has_unsplit or not _splits:
        _opts[UNSPLIT_LABEL] = UNSPLIT

    def _default_split(options, dose_tokens):
        """The split the dropdown opens on: the first option (in the dropdown's
        sorted order) that is a declared DOSE split, else the first option;
        None when there is none. A declared dose split is where a dose label
        means something, so that is where a reader starts."""
        dose = {str(t) for t in (dose_tokens or ()) if str(t)}
        return next((o for o in options if o in dose), options[0] if options else None)

    def _dose_tokens(value):
        """One `experiments.dose_splits` cell as split tokens: a JSON list as
        the warehouse writes it (or a list, should a driver hand one back);
        NULL, blank or unreadable is none known."""
        import json as _json

        if isinstance(value, (list, tuple)):
            parsed = list(value)
        elif value is None or not str(value).strip():
            return set()
        else:
            try:
                parsed = _json.loads(str(value))
            except ValueError:
                return set()
        if not isinstance(parsed, list):
            return set()
        return {str(t) for t in parsed if t is not None and str(t).strip()}

    #: The default: a split the CHOSEN configurations declare a dose split
    #: (`experiments.dose_splits`, the members' `analysis.factors.dose_splits`
    #: as split tokens). None declared, or a database built before the
    #: column, opens on the first split.
    _dose: set[str] = set()
    if dose_df is not None and not dose_df.is_empty():
        for _r in dose_df.iter_rows(named=True):
            if str(_r["strain_condition"]) in _chosen:
                _dose |= _dose_tokens(_r["dose_splits"])
    _default = _default_split(_splits, _dose) or UNSPLIT_LABEL
    split_select = mo.ui.dropdown(
        options=_opts,
        value=next(k for k, v in _opts.items() if v == _default or k == _default),
        label="",
    )
    split_title = f"Split ({len(_opts)} available)"
    #: What SEPARATES the traces. "group" is the cross-question comparison,
    #: "configuration" the cross-pair one the corpus database exists for, and
    #: "replicate" the reproducibility view.
    compare_select = mo.ui.dropdown(
        options={
            "configuration (compare strain pairs)": "strain_condition",
            "group (compare named groups)": "experiment_group",
            "replicate (compare acquisitions)": "replicate",
            "nothing — pool them": "",
        },
        value="configuration (compare strain pairs)",
        label="",
    )
    return (
        celltype_multiselect, celltype_title, compare_select,
        replicate_multiselect, replicate_title, role_channels, split_select,
        split_title,
    )


@app.cell(hide_code=True)
def _(
    celltype_multiselect,
    celltype_title,
    colour_binding_note,
    compare_select,
    condition_multiselect,
    condition_title,
    db_input,
    db_title,
    group_multiselect,
    group_title,
    metric_select,
    metric_title,
    mo,
    normalise_toggle,
    points_toggle,
    radius_select,
    radius_title,
    replicate_multiselect,
    replicate_title,
    recorded_colours_note,
    replicates_toggle,
    split_select,
    split_title,
    stale_split_pointer,
    status,
    variant_field,
):
    #: EVERY shared control lives here, docked beside the panels, so changing
    #: one never means scrolling back up to find it or back down to see what it
    #: did. Panel-specific controls (the interface variant,
    #: the radius correlation flavour, the canvas traces) stay with their panel.
    #:
    #: Titles sit ABOVE their control, as markdown, rather than as the element's
    #: own inline label: inline, the label takes a column on the left and the
    #: control is squeezed into what is left — unreadable on a laptop.
    def _field(title, elem):
        return mo.vstack([mo.md(f"**{title}**"), elem], gap=0.2)

    mo.sidebar(
        [
            mo.md("## Study Explorer · database"),
            mo.md("*One study: every analysis in `growth_database.duckdb`, "
                  "across replicates. The growth-rate CSV view is `unified_explore.py`.*"),
            _field(db_title, db_input),
            status,
            stale_split_pointer,
            mo.md("### Who"),
            _field(group_title, group_multiselect),
            _field(condition_title, condition_multiselect),
            _field(replicate_title, replicate_multiselect),
            mo.md("### What"),
            _field(split_title, split_select),
            _field(celltype_title, celltype_multiselect),
            colour_binding_note,
            *(
                [mo.callout(mo.md(recorded_colours_note), kind="warn")]
                if recorded_colours_note else []
            ),
            _field(radius_title, radius_select),
            variant_field,
            _field("Separate traces by", compare_select),
            _field(metric_title, metric_select),
            normalise_toggle,
            replicates_toggle,
            points_toggle,
        ],
        width="22rem",
    )
    return


@app.cell(hide_code=True)
def _(
    UNSPLIT,
    UNSPLIT_LABEL,
    celltype_multiselect,
    compare_select,
    condition_multiselect,
    group_multiselect,
    pl,
    replicate_multiselect,
    role_channels,
    split_select,
    with_organism,
):
    def split_is_selected(col: str):
        """The split predicate, as a polars expression — the ONE door for it.

        The root scope is NULL (or empty) on disk, so it cannot be compared to
        the `(unsplit)` label the dropdown shows. Every frame filter and the SQL
        counterpart below go through here so the two cannot drift.
        """
        if split_select.value == UNSPLIT:
            return pl.col(col).is_null() | (pl.col(col).cast(pl.String) == "")
        return pl.col(col) == split_select.value

    def split_name() -> str:
        """What to CALL the chosen scope in a title — never the empty sentinel."""
        return str(split_select.value) or UNSPLIT_LABEL

    def split_sql(col: str) -> str:
        """The same predicate for a query — `f.split` in the stored-fit reads."""
        if split_select.value == UNSPLIT:
            return f"({col} is null or {col} = '')"
        return f"{col} = '{str(split_select.value).replace(chr(39), chr(39) * 2)}'"

    def sel(df, *, split=True, channel=True):
        """Narrow a frame to the current selection — the ONE door for it.

        Every panel goes through here, so "across replicates" always names the
        replicates in the control above rather than whatever the query returned.
        A frame missing one of the columns is filtered on the ones it has.
        """
        if df is None or df.is_empty():
            return df
        out = df
        if "experiment_group" in out.columns:
            out = out.filter(
                out["experiment_group"].is_in(list(group_multiselect.value))
            )
        if "strain_condition" in out.columns:
            out = out.filter(
                out["strain_condition"].is_in(list(condition_multiselect.value))
            )
        if "replicate" in out.columns:
            out = out.filter(
                out["replicate"].is_in(list(replicate_multiselect.value))
            )
        if split:
            for col in ("split", "split_label"):
                if col in out.columns:
                    out = out.filter(split_is_selected(col))
                    break
        # Every panel keys its legend and its means on the ORGANISM, not the
        # channel — see `organism_of` — and the sidebar selects CELL TYPES
        # (`role_of`, `by_cell_group`), so the role is attached before the filter
        # reads it.
        out = with_organism(out)
        if channel and out is not None and not out.is_empty():
            _picked = list(celltype_multiselect.value)
            if "role" in out.columns:
                out = out.filter(out["role"].is_in(_picked))
            elif "channel" in out.columns:
                # No `strain_condition`, so no role per row: keep the channels
                # that carry a picked cell type in the chosen configurations —
                # exact unless one configuration's channels are swapped.
                _chans = set().union(*(role_channels.get(r, set()) for r in _picked))
                out = out.filter(out["channel"].is_in(sorted(_chans)))
        return out

    def unoffered_note(df) -> str:
        """Names the rows of ``df`` whose cell type no **Cell types** option
        names, so `sel` can never keep them; ``""`` when there are none.

        A stage that pools a level names a mixed plate's group in the channel
        column (`named_channel_sql`). Where `cell_identity` no longer names that
        group, or the database has no such table, the row's cell type is the
        group's own name, which no option offers. A row merely
        unticked is not named: the sidebar already says what is picked.

        Args:
            df: A panel's rows before `sel`.
        """
        rows = sel(df, channel=False)
        if rows is None or rows.is_empty() or "role" not in rows.columns:
            return ""
        rows = rows.filter(~pl.col("role").is_in(sorted(role_channels)))
        if rows.is_empty():
            return ""
        names = sorted({
            f"{r['strain_condition']} {r['replicate']} ({r['channel']})"
            if "replicate" in rows.columns else str(r["channel"])
            for r in rows.iter_rows(named=True)
        })
        return (
            f"_**Not drawn:** {', '.join(names)}. No **Cell types** option names "
            "their cell type, which the options list from the chosen "
            "configurations' growth tables. A channel spelt `<channel>-<cell type>` "
            "is a group a stage wrote for a plate imaging the pair both ways "
            "round, which this database's `cell_identity` no longer names, or it "
            "has no `cell_identity`: rebuild it with `friendchip growth-database`._"
        )

    def group_key(df) -> str:
        """The column traces are separated by, or "" to pool.

        Falls back to pooling only when the chosen column is not in the frame —
        never silently, because a panel that pools when you asked it to compare
        is the collapsed mean this control exists to prevent.
        """
        want = compare_select.value
        return want if want and df is not None and want in df.columns else ""

    def selection_note(df) -> str:
        """What a panel is ACTUALLY showing, named, under its chart."""
        if df is None or df.is_empty():
            return "*Nothing matches the current selection.*"
        def _vals(col):
            return sorted({str(v) for v in df[col].to_list()}) \
                if col in df.columns else []
        groups, conds, reps, chans, orgs = (
            _vals("experiment_group"), _vals("strain_condition"),
            _vals("replicate"), _vals("channel"), _vals("organism"),
        )
        bits = []
        if orgs:
            bits.append(f"**organisms**: {', '.join(orgs)}")
        if groups:
            bits.append(f"**{len(groups)} group(s)**: {', '.join(groups)}")
        if conds:
            bits.append(f"**{len(conds)} configuration(s)**: {', '.join(conds)}")
        if reps:
            bits.append(f"**{len(reps)} replicate(s)**: {', '.join(reps)}")
        if chans:
            bits.append(f"channels: {', '.join(chans)}")
        return " · ".join(bits)
    return (
        group_key, sel, selection_note, split_is_selected, split_name,
        split_sql, unoffered_note,
    )


@app.cell(hide_code=True)
def _(mo):
    #: Which tab is open. A UI element is rebuilt whenever the cell that creates
    #: it re-runs, and the tabs cell re-runs on EVERY dropdown change (its
    #: content does) — without this the notebook snapped back to the first tab
    #: each time a control moved, which is the scroll problem in a new shape.
    get_tab, set_tab = mo.state("Growth")
    return get_tab, set_tab


@app.cell(hide_code=True)
def _(has, has_stale_split_outputs, mo, pl, q, replicate_expr):
    def stale_split_rows(records):
        """One row per output a build left out, from ``(replicate, strain
        condition, experiments.stale_split_outputs)`` triples: the column is a
        JSON list of paths relative to `Growth_rates_analysis/`, a body table's
        left-out rows spelt ``<table> (rows of split <label>)``. NULL and ``[]``
        name nothing; text that is not a JSON list is named as unreadable
        rather than dropped."""
        import json

        out = []
        for replicate, condition, text in records:
            if text is None:
                continue
            try:
                entries = json.loads(text)
            except (TypeError, ValueError):
                entries = None
            if not isinstance(entries, list):
                entries = [f"(record unreadable: {text})"]
            for entry in entries:
                if str(entry).strip():
                    out.append({
                        "replicate": replicate,
                        "strain_condition": condition,
                        "left out": str(entry),
                    })
        return out

    #: What `friendchip growth-database` left out of this warehouse as an
    #: earlier run's split outputs: while splits are declared it reads a measure
    #: file only from a declared split's folder, so the flat files an unsplit
    #: run left behind and the folder of a split the config no longer declares
    #: are not rows. The build names them in `experiments.stale_split_outputs`;
    #: the Overview tab lists them and the sidebar, seen from every tab, points
    #: there. Queried only where the column exists.
    _stale = stale_split_rows(q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        "e.stale_split_outputs from experiments e order by 2, 1"
    ).iter_rows()) if has("experiments") and has_stale_split_outputs else []
    stale_split_panel = mo.md("")
    stale_split_pointer = mo.md("")
    if has("experiments") and not has_stale_split_outputs:
        stale_split_panel = mo.md(
            "_This database predates `experiments.stale_split_outputs`, so the "
            "outputs an earlier run left beside the declared splits (an unsplit "
            "run's flat files, a split the config no longer declares) may have "
            "been read as rows. Rebuild it with `friendchip growth-database` to "
            "leave them out and name them here._"
        )
    elif _stale:
        _n = len({(r["replicate"], r["strain_condition"]) for r in _stale})
        stale_split_panel = mo.vstack([
            mo.md("### Earlier runs' split outputs the build left out"),
            mo.md(
                "While an experiment declares splits, the build reads a measure file "
                "only from a declared split's folder. The entries below are an earlier "
                "run's and are **not** in any panel. `<table> (rows of split <label>)` "
                "is a table whose rows of that split were left out. Delete the "
                "folders, or re-run the analysis that wrote the table. Then rebuild."
            ),
            pl.DataFrame(_stale),
        ])
        stale_split_pointer = mo.callout(mo.md(
            f"The build left out an earlier run's split outputs in {_n} "
            f"acquisition{'s' if _n != 1 else ''}; the Overview tab names them."
        ), kind="warn")
    return stale_split_panel, stale_split_pointer


@app.cell(hide_code=True)
def _(
    TABLE_NOTES,
    group_expr,
    has,
    has_named_groups,
    mo,
    pl,
    q,
    query_errors,
    replicate_expr,
    stale_split_panel,
    table_names,
    tables,
):
    if tables.height:
        _counts = []
        for _t in sorted(table_names):
            _n = q(f'select count(*) n from "{_t}"')
            _counts.append({
                "table": _t,
                "rows": int(_n["n"][0]) if _n.height else 0,
                "what it answers": TABLE_NOTES.get(_t, "view" if _t.startswith("v_") else ""),
            })
        overview = pl.DataFrame(_counts)
    else:
        overview = pl.DataFrame()
    experiments = q(
        "select " + replicate_expr("e") + " as replicate, "
        + group_expr("e") + " as experiment_group, e.strain_condition, "
        "e.date, e.microscope, e.dq_trustworthy, e.n_positions from experiments e "
        "order by experiment_group, e.strain_condition, 1"
    ) if has("experiments") else None
    overview_panel = mo.vstack([
        mo.md("""
        This notebook reads `growth_database.duckdb`: every analysis of the
        study, **across replicates**. A replicate is one **acquisition** (date +
        microscope). The sidebar's first control picks the **experiment group**,
        such as `Prototroph + Auxotroph`.

        **Every chart is live**: scroll to zoom, drag to pan, double-click to
        reset. Click a legend entry to isolate it, shift-click to add others,
        background to show all.
        """),
        mo.md(
            "" if has_named_groups else
            "⚠️ _This database predates named experiment groups, so each strain pair "
            "stands in for its own group. Rebuild it (`friendchip growth-database "
            "--study <dir>`) to get them._"
        ),
        # Shown BEFORE any chart: a failed query below renders as an empty panel,
        # and an empty panel is indistinguishable from an analysis this study
        # never ran.
        mo.md(
            "### ⚠️ Queries that failed\n\n"
            + "\n".join(f"- `{e}`" for e in sorted(set(query_errors.values())))
        ) if query_errors else mo.md(""),
        mo.md("### What this study contains"),
        overview,
        mo.md("### Acquisitions in this study"),
        experiments if experiments is not None and experiments.height else mo.md(
            "_No `experiments` table. Rebuild the database._"
        ),
        stale_split_panel,
    ])
    return (overview_panel,)


# ─── The sparse-channel gate ─────────────────────────────────────────────────
@app.cell(hide_code=True)
def _():
    #: COPIED from `friendchip.runners._helpers.factors` (a template cannot import
    #: FriendChip): `MIN_CELLS_PER_FRAME` and `drop_sparse_channels`, which every
    #: runner passes a growth table through before a LEVEL statistic. Without
    #: it this notebook would average rows the runners drop: one chamber holding
    #: two cells per frame can move a whole level's mean on its own.
    #: `SparseGateParityTests`
    #: executes this copy against production; change both or neither.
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

    return MIN_CELLS_PER_FRAME, position_name, position_number, sparse_channel_gate


@app.cell(hide_code=True)
def _(
    MIN_CELLS_PER_FRAME, cell_group_sql, group_expr, growth_columns, has,
    has_dose_factor, iface_columns, metric_select, pl, q, replicate_expr, sparse_channel_gate,
    sheet_role_sql, whole_sql, iface_source,
):
    #: A metric is only NAMED in a query where its table has the column; else
    #: the value is NULL and the panel says why (`metric_absent`). Naming it
    #: anyway fails the whole query, and the panel then read "nothing matches"
    #: — true-looking, and about the wrong thing.
    def _metric_sql(alias: str, columns: set) -> str:
        if metric_select.value in columns:
            return f"try_cast({alias}.{metric_select.value} as double)"
        return "cast(null as double)"

    #: The sparse-channel gate's two inputs, NULL where the table lacks them.
    def _sparse_sql(alias: str, columns: set) -> str:
        count = (
            f"try_cast({alias}.cells_per_frame_median as double)"
            if "cells_per_frame_median" in columns else "cast(null as double)"
        )
        flag = (
            f"{alias}.below_min_cells" if "below_min_cells" in columns
            else "cast(null as boolean)"
        )
        # The partner's count: TRUE where the row's own count is fine
        # but its prototroph / auxotroph partner is below the gate in a dose
        # split its experiment declared; NULL on a database built before it.
        partner = (
            f"{alias}.partner_below_min_cells" if "partner_below_min_cells" in columns
            else "cast(null as boolean)"
        )
        # The user's declared exclusion, judged at build time from
        # each experiment's own config; NULL on a database built before it.
        declared = (
            f"{alias}.declared_excluded" if "declared_excluded" in columns
            else "cast(null as boolean)"
        )
        why = (
            f"{alias}.declared_exclusion_reason"
            if "declared_exclusion_reason" in columns else "cast(null as varchar)"
        )
        return (
            f"{count} as cells_per_frame_median, {flag} as below_min_cells, "
            f"{partner} as partner_below_min_cells, "
            f"{declared} as declared_excluded, {why} as declared_exclusion_reason"
        )

    #: The DOSE beside the grouping level: `dose_factor` names the factor an
    #: acquisition binds to `analysis.factors.dose` (NULL where it binds none),
    #: `dose_value` its level at the position, which the warehouse keeps as
    #: `cm`. The two roles may bind different factors (grouped by a medium or an
    #: inducer, dosed with an antibiotic), so `level` cannot stand in for the
    #: dose: the Growth panel reads these through `dose_view`.
    #: NULL where the database predates them.
    def _dose_sql(alias: str, columns: set) -> str:
        factor = (
            "nullif(trim(e.dose_factor), '')" if has_dose_factor
            else "cast(null as varchar)"
        )
        value = (
            f"try_cast({alias}.cm as double)" if "cm" in columns
            else "cast(null as double)"
        )
        return f"{factor} as dose_factor, {value} as dose_value"

    #: The tables that lack the chosen metric outright (empty when both carry it).
    metric_absent = {
        t for t, cols in (("growth_data", growth_columns),
                          ("interface_growth_data", iface_columns))
        if cols and metric_select.value not in cols
    }
    #: `level` is carried as TEXT and `dose` as its numeric reading. The first
    #: version kept only the number, so a Medium or Species axis — any
    #: categorical factor — cast to null and was filtered away: the panel drew
    #: nothing and said nothing. A categorical
    #: level is drawn on a nominal axis through `level_x`; only the numeric
    #: operations (a dose line, normalising to dose 0, the Greulich curve) are
    #: gated on the axis being numeric.
    #: `axis_factor` is WHICH QUANTITY the level is a level OF, carried from
    #: `experiments.group_by_factor`. Without it a corpus selection pooled two
    #: configurations that vary DIFFERENT things but spell their levels the same
    #: — `Antibiotic_uM` 0/5 and a hypothetical `Temperature_C` 0/5 land on one
    #: "Dose" axis and are averaged together. The reader exists to
    #: compare experiment groups, so a shared numeric spelling is not evidence
    #: of a shared factor; `axis_note` below is what gates the pooling.
    #: `cell_group` beside the channel, the cell type each chamber holds on it
    #: (`cell_group_sql`): on a plate mixing orientations a channel's mean would
    #: average two cell types.
    _group_g, _group_join_g = cell_group_sql("g")
    _group_i, _group_join_i = cell_group_sql("i")
    #: The sheet's role at each interface chamber, NULL where it says none: what
    #: `mixed_plate_note` tells an unknown role from a pair without a prototroph by.
    _role_i, _, _role_join_i = sheet_role_sql("i")
    growth = q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, "
        "e.experiment_id, "
        "coalesce(nullif(e.group_by_factor, ''), '(unbound)') as axis_factor, "
        f"g.channel, {_group_g} as cell_group, "
        "g.split_label, g.position, e.date, e.microscope, "
        f"{_sparse_sql('g', growth_columns)}, "
        "try_cast(g.level as varchar) as level, "
        "try_cast(g.level as double) as dose, "
        f"{_dose_sql('g', growth_columns)}, "
        f"{_metric_sql('g', growth_columns)} as value "
        "from growth_data g join experiments e using (experiment_id) "
        f"{_group_join_g} where e.dq_trustworthy is not false "
        f"and {whole_sql('g', 'growth_data')}"
    ) if has("growth_data", "experiments") else None
    #: The SAME measurement restricted to a distance condition — each member's
    #: `interface_<R>um` scope rows (`iface_source`), at the
    #: same position x channel x split granularity — so the Growth panel can be
    #: drawn at a radius instead of over the whole chamber.
    iface_growth = q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, "
        "e.experiment_id, "
        "coalesce(nullif(e.group_by_factor, ''), '(unbound)') as axis_factor, "
        f"i.channel, {_group_i} as cell_group, {_role_i} as sheet_role, "
        "i.split as split_label, i.position, e.date, e.microscope, "
        f"{_sparse_sql('i', iface_columns)}, "
        "i.interface_variant, i.distance_condition, i.scope, "
        "try_cast(i.radius_microns as double) as radius_microns, "
        "try_cast(i.level as varchar) as level, "
        "try_cast(i.level as double) as dose, "
        f"{_dose_sql('i', iface_columns)}, "
        f"{_metric_sql('i', iface_columns)} as value "
        f"from {iface_source} i join experiments e using (experiment_id) "
        f"{_group_join_i} {_role_join_i} where e.dq_trustworthy is not false"
    ) if iface_source is not None and has("experiments") else None

    #: The gate's inputs for a table keyed by POSITION but not carrying the
    #: count itself (`depth_correlations`, `partner_fraction_bins`): the
    #: whole-chamber `growth_data` verdict, one row per experiment x position x
    #: channel x split, so the join cannot multiply rows. Returns `(select,
    #: join)` fragments naming the four columns the growth frames carry, which
    #: is what lets `leave_declared` / `leave_sparse` take the result
    #: unchanged. Scopes are not pooled: only `whole_chamber` rows are read.
    #: Without `growth_data` the columns are NULL and the gate says it could
    #: not run. A position with no growth row stays (unmeasured, not empty).
    def position_gate_sql(alias: str, channel: str = "") -> tuple[str, str]:
        # `channel`: the channel as `named_channel_sql` gives it, for a table that
        # may name the group instead; its join comes first.
        fields = (
            ("cells_per_frame_median",
             "min(try_cast(g.cells_per_frame_median as double))", "double"),
            ("below_min_cells", "bool_or(g.below_min_cells)", "boolean"),
            ("partner_below_min_cells",
             "bool_or(g.partner_below_min_cells)", "boolean"),
            ("declared_excluded", "bool_or(g.declared_excluded)", "boolean"),
            ("declared_exclusion_reason",
             "max(g.declared_exclusion_reason)", "varchar"),
        )
        if not has("growth_data") or not (
            {"position", "channel", "split_label"} <= growth_columns
        ):
            return ", ".join(f"cast(null as {t}) as {n}" for n, _, t in fields), ""
        outer = ", ".join(
            (f"gp.{n}" if n in growth_columns else f"cast(null as {t})") + f" as {n}"
            for n, _, t in fields
        )
        inner = ", ".join(
            (f"{e} as {n}" if n in growth_columns else f"cast(null as {t}) as {n}")
            for n, e, t in fields
        )
        join = (
            "left join (select g.experiment_id, g.channel as gc, "
            "g.split_label as gs, try_cast(g.position as double) as gpos, "
            f"{inner} from growth_data g where {whole_sql('g', 'growth_data')} "
            "group by 1, 2, 3, 4) gp "
            f"on gp.experiment_id = {alias}.experiment_id "
            f"and gp.gc = {channel or f'{alias}.channel'} and gp.gs = {alias}.split "
            f"and gp.gpos = try_cast({alias}.position as double)"
        )
        return outer, join

    #: THE SPARSE-CHANNEL GATE, at the door both growth frames come through. A
    #: position × channel holding a handful of cells is not a replicate of its
    #: level, and every runner leaves it out of its level statistics; averaged
    #: in, one chamber holding two cells per frame can move a whole level's
    #: mean on its own. The warehouse's own verdict comes first:
    #: `below_min_cells`, judged at build time against EACH experiment's
    #: `growth_analysis.min_cells_per_frame`. A database built before it is gated here on
    #: `cells_per_frame_median` at the default threshold, without the coupled
    #: gate (its rows carry no roles), and every panel SAYS so, whatever it left
    #: out. With neither column the gate cannot run, and the panel says
    #: that too. The rows left out are kept in `sparse_out` so the panel can
    #: name the ones in its selection.
    #: A position a member DECLARED excluded (`declared_excluded`)
    #: leaves FIRST, whatever its count, and is kept in `declared_out` so the
    #: panel names it with its reason.
    def leave_declared(frame, columns):
        if frame is None or frame.is_empty() or "declared_excluded" not in columns:
            return frame, None
        _flag = frame["declared_excluded"].fill_null(False)
        return frame.filter(~_flag), frame.filter(_flag)

    def leave_sparse(frame, columns):
        if frame is None or frame.is_empty():
            return frame, None, ""
        if "below_min_cells" in columns:
            _bad = frame["below_min_cells"].fill_null(False)
            # A level statistic leaves BOTH when either strain is below the gate
            # (the coupled gate): the partner's flag is the second
            # half of the verdict. A database built before it has no such column:
            # the pair is then judged one strain at a time, and the panel says so.
            if "partner_below_min_cells" in columns:
                _bad = _bad | frame["partner_below_min_cells"].fill_null(False)
            return frame.filter(~_bad), frame.filter(_bad), (
                "flag" if "partner_below_min_cells" in columns else "flag-no-partner"
            )
        _cols = set(frame.columns) - (
            set() if "cells_per_frame_median" in columns
            else {"cells_per_frame_median"}
        )
        _keep, _dropped, _reason, _applied, _, _ = sparse_channel_gate(
            list(frame.iter_rows(named=True)), _cols, MIN_CELLS_PER_FRAME
        )
        if not _applied:
            return frame, None, _reason
        _mask = pl.Series(_keep, dtype=pl.Boolean)
        return frame.filter(_mask), frame.filter(~_mask), "fallback"

    growth, _decl_whole = leave_declared(growth, growth_columns)
    iface_growth, _decl_iface = leave_declared(iface_growth, iface_columns)
    declared_out = {"whole": _decl_whole, "iface": _decl_iface}
    growth, _out_whole, _basis_whole = leave_sparse(growth, growth_columns)
    iface_growth, _out_iface, _basis_iface = leave_sparse(iface_growth, iface_columns)
    sparse_out = {"whole": (_out_whole, _basis_whole),
                  "iface": (_out_iface, _basis_iface)}
    return (
        declared_out, growth, iface_growth, leave_declared, leave_sparse,
        metric_absent, position_gate_sql, sparse_out,
    )


@app.cell(hide_code=True)
def _(iface_growth, mo):
    #: WHICH CELLS every panel that can be restricted is drawn over: the whole
    #: chamber, or only those within a distance condition's radius of a
    #: partner. A SIDEBAR control since 2026-09-15 (user): it used to sit
    #: inside the Growth panel, so the Interface panel had its own variant
    #: picker and the two could disagree. The RADIUS is chosen here; WHICH
    #: CHANNELS it restricts is the next control, shown only once a radius is
    #: chosen. Until 2026-09-15 one dropdown held `variant|condition` pairs,
    #: so each radius was listed once per variant and two questions read as
    #: one axis (user).
    _opts = {"Whole chamber (every tracked cell)": ""}
    if iface_growth is not None and not iface_growth.is_empty():
        for _c in sorted({
            str(c) for c in iface_growth["distance_condition"].unique().to_list() if c
        }):
            _opts[_c] = _c
    radius_title = "Cells within (interface radius)"
    radius_select = mo.ui.dropdown(
        options=_opts, value="Whole chamber (every tracked cell)", label="",
    )
    return radius_select, radius_title


@app.cell(hide_code=True)
def _(iface_growth, mo, radius_select):
    #: WHICH CELL TYPES the radius restricts — the `interface_variant` of the
    #: interface rows: `interface` restricts both to the interface;
    #: `chamber_Prototroph_interface_Auxotroph` takes the prototroph over the
    #: whole chamber and only the auxotroph at the interface, whichever channel
    #: holds each at a position. A legacy `interface_growth_data` table names the
    #: two CHANNELS instead, the prototroph's first (`chamber_mCherry_interface_GFP`
    #: on a reversed pair), and every such token takes the one label. The options
    #: are read from the data for the chosen radius, so a study that carries one
    #: variant offers one.
    def variant_label(token: str) -> str:
        if token == "interface":
            return "Both cell types at the interface"
        import re

        if re.fullmatch(r"chamber_.+_interface_.+", token or ""):
            return "Prototroph whole chamber + auxotroph at the interface"
        return token

    _opts = {}
    if radius_select.value and iface_growth is not None and not iface_growth.is_empty():
        _at = iface_growth.filter(iface_growth["distance_condition"] == radius_select.value)
        for _v in sorted({str(v) for v in _at["interface_variant"].unique().to_list() if v}):
            # A legacy table's two channel orders of one role layout are one
            # option: the label is the key, and both tokens stay selectable.
            _opts.setdefault(variant_label(_v), []).append(_v)
    variant_title = "Restrict which cell types"
    variant_select = mo.ui.dropdown(
        options=_opts or {"—": ""},
        value=next(iter(_opts)) if _opts else "—",
        label="",
    )
    #: Empty when no radius is chosen: the sidebar shows the control only then.
    variant_field = (
        mo.vstack([mo.md(f"**{variant_title}**"), variant_select], gap=0.2)
        if _opts else mo.md("")
    )
    return variant_field, variant_label, variant_select


@app.cell(hide_code=True)
def _(
    declared_out, has_cell_identity, iface_growth, mo, pl, position_name,
    position_number, radius_select, sel, sparse_out, split_is_selected,
    variant_label, variant_select,
):
    def mixed_plate_note(variant, condition="", narrow=sel):
        """Names the positions the prototroph-whole, auxotroph-interface view
        leaves out because the sheet does not pair a prototroph with an
        auxotroph there; empty on any other view, and where it leaves none out.

        A position is named where its roles are unknown, or where its plate
        holds other cell types on the same channel elsewhere. A whole
        acquisition of another pairing (two auxotrophs) is not: the view is not
        about it. Positions are read off the rows *Both cell types at the
        interface* draws, so the note never sends a reader to a view without
        them. A chamber a gate left out is the gate's note to name.

        Args:
            variant: The `interface_variant` tokens drawn.
            condition: The one distance drawn; every distance when empty.
            narrow: What the panel draws of a frame: the sidebar's selection.
        """
        rows = iface_growth
        if (
            rows is None or rows.is_empty() or not variant
            or not all(str(v).startswith("chamber_") for v in variant)
            or not {"cell_group", "interface_variant", "sheet_role"} <= set(rows.columns)
        ):
            return mo.md("")
        chamber = ["experiment_id", "position"]
        in_view = pl.concat([
            f.filter(pl.col("interface_variant").is_in(list(variant))).select(chamber)
            for f in (rows, sparse_out["iface"][0], declared_out["iface"])
            if f is not None and not f.is_empty()
        ]).unique()
        out = narrow(rows.filter(
            (pl.col("interface_variant") == "interface")
            & pl.col("value").is_not_null()
            # Without `cell_identity` no chamber's own cell type can be read, so
            # every position the view leaves out is named, saying the database
            # cannot tell why.
            & (
                ((pl.col("cell_group") != pl.col("channel"))
                 | pl.col("sheet_role").is_null())
                if has_cell_identity else True
            )
            & (pl.col("distance_condition") == condition if condition else True)
        ).join(in_view, on=chamber, how="anti"))
        if out.is_empty():
            return mo.md("")
        partly = set(in_view["experiment_id"].to_list())
        names = []
        for (cond, rep, exp), of in sorted(
            out.group_by(["strain_condition", "replicate", "experiment_id"])
        ):
            # Positions only where the view draws the acquisition's others.
            at = sorted(
                {position_number(p) for p in of["position"].to_list()} - {None}
            ) if exp in partly else []
            names.append(
                f"{cond} {rep}"
                + (f" ({', '.join(position_name(n) for n in at)})" if at else "")
            )
        why = (
            "The sample sheet does not pair a prototroph with an auxotroph there, "
            "and this view needs both."
            if has_cell_identity else
            "This view needs one cell type per channel from the sheet, and the "
            "sheet gives a channel there none: the pair may be imaged both ways "
            "round, or no prototroph and auxotroph is declared. This database has "
            "no `cell_identity` to tell which; rebuild it with "
            "`friendchip growth-database`."
        )
        return mo.callout(mo.md(
            f"**Left out of this view:** {', '.join(names)}. {why} "
            f"*{variant_label('interface')}* draws the cells there: pick it under "
            "**Restrict which cell types** in the sidebar, shown once a **Cells "
            "within** radius is picked."
        ), kind="info")

    #: The Growth panel's view, and the canvas's: the same cells, but the canvas
    #: reads the whole database, one split at a time.
    _view = (
        (list(variant_select.value), radius_select.value)
        if radius_select.value and variant_select.value else ([], "")
    )
    growth_mixed_note = mixed_plate_note(*_view)
    canvas_mixed_note = mixed_plate_note(
        *_view, narrow=lambda df: df.filter(split_is_selected("split_label")))
    return canvas_mixed_note, growth_mixed_note, mixed_plate_note


@app.cell(hide_code=True)
def _(has, has_analysis_params, mo, q, replicate_expr):
    #: Which pooled replicates were analysed with DIFFERENT parameters.
    #: `experiments.analysis_params_sha256` hashes the analysis choices (the
    #: sections `params_sha256` covers) and leaves out what describes one
    #: acquisition: the split timeline, declared exclusions, the factor binding,
    #: the file's pixel calibration, `lineage_selection.analysis_end_frame` and the
    #: declared experiment type (growth_database's `_ANALYSIS_PARAMS_LEFT_OUT`;
    #: `StudyExplorerNamesReplicatesAnalysedDifferentlyTests` holds the two lists
    #: together). Replicates
    #: are compared WITHIN a strain pair, which is what a panel averages across.
    #: This SHOWS a disagreement and drops nothing; the digest does not depend on
    #: the split, so the Split selector acts through `sel()` on the frame passed in
    #: (only acquisitions with rows in the chosen split are compared, never pooled
    #: across splits).
    analysis_hashes = (
        {
            (r["replicate"], r["strain_condition"]): r["h"]
            for r in q(
                "select " + replicate_expr("e") + " as replicate, "
                "e.strain_condition, e.analysis_params_sha256 as h from experiments e"
            ).iter_rows(named=True)
            if r["h"]
        }
        if has_analysis_params and has("experiments") else {}
    )

    def params_disagreement(pairs, hashes):
        """{strain pair: {digest: [replicates]}} for the pairs whose replicates
        carry more than one digest; `{}` when they all agree. `pairs` holds
        (strain_condition, replicate); one with no recorded digest is skipped."""
        by_pair = {}
        for _cond, _rep in sorted({(str(c), str(r)) for c, r in pairs}):
            _h = hashes.get((_rep, _cond))
            if _h:
                by_pair.setdefault(_cond, {}).setdefault(_h, []).append(_rep)
        return {c: h for c, h in by_pair.items() if len(h) > 1}

    def params_disagreement_note(selected, *, say_missing=False, pooled=True):
        """The callout under a panel: which acquisitions differ. `selected` is the
        panel's rows after `sel()`. `pooled` is False when the panel compares by
        replicate, so nothing is pooled. `say_missing` is set by ONE panel (Growth), so
        an older database is told to rebuild once, not once per tab."""
        if not has_analysis_params:
            if say_missing and has("experiments"):
                return mo.callout(mo.md(
                    "**Replicate parameters not checked:** this database predates "
                    "`experiments.analysis_params_sha256`. Rebuild it with "
                    "`friendchip growth-database` to see whether the "
                    "replicates were analysed with the same parameters."
                ), kind="warn")
            return mo.md("")
        if (
            selected is None or selected.is_empty()
            or "replicate" not in selected.columns
            or "strain_condition" not in selected.columns
        ):
            return mo.md("")
        _pairs = selected.select(["strain_condition", "replicate"]).unique().iter_rows()
        _bad = params_disagreement(_pairs, analysis_hashes)
        if not _bad:
            return mo.md("")
        _lines = []
        for _cond, _by_hash in sorted(_bad.items()):
            _lines.append(
                f"- **{_cond}**: " + " · ".join(
                    f"{', '.join(reps)} (`{h[:8]}`)"
                    for h, reps in sorted(_by_hash.items(), key=lambda kv: kv[1])
                )
            )
        return mo.vstack([
            mo.callout(mo.md(
                f"**{'Pooled replicates' if pooled else 'Replicates'} were analysed "
                f"with different parameters** in {len(_bad)} configuration(s). "
                f"They are all drawn; nothing is left out."
            ), kind="warn"),
            mo.accordion({"Which acquisitions differ": mo.md(
                "Acquisitions sharing a digest used the same analysis settings. The "
                "digest covers those settings, not the split timeline (the frame "
                "windows), declared exclusions, factor binding, pixel calibration, "
                "the lineage-selection end frame or the experiment type. To see the "
                "settings, diff the members' `friendchip_config.json`.\n\n"
                + "\n".join(_lines)
            )}),
        ], gap=0.3)

    return params_disagreement, params_disagreement_note


@app.cell(hide_code=True)
def _(MIN_CELLS_PER_FRAME, mo, position_name):
    def left_out_note(_out, _decl, _basis):
        """The note naming what a gate left out of one panel: declared
        exclusions and sparse chambers, or why the gate did not run.
        `_out`/`_decl` are the left-out rows already narrowed to the
        panel's selection; `_basis` is `flag`, `fallback` or the reason."""
        #: What this panel's selection LEAVES OUT, said once and tidily:
        #: one summary line, the detail folded into an accordion and
        #: grouped — declared exclusions by acquisition and reason with positions
        #: as ranges ("Pos06–10", not one reason repeated five times), sparse
        #: chambers by acquisition with their cell type and count. Built from the
        #: rows themselves; `sparse_channel_gate` (a parity copy of the runners'
        #: gate) stays untouched and its label strings are not re-parsed.
        def _acq(r):
            _date, _mic = str(r.get("date") or ""), str(r.get("microscope") or "")
            return f"{_date} · {_mic}" if _date and _mic else str(r.get("replicate") or "?")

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

        # The declared rows leave first and are never also called sparse — the
        # gate's own rule, kept here by dropping them from `_out`.
        _declared_keys = {
            (_acq(r), _posnum(r.get("position")))
            for r in (_decl.iter_rows(named=True)
                      if _decl is not None and not _decl.is_empty() else [])
        }
        _by_reason: dict[tuple[str, str], set[int]] = {}
        for _r in (_decl.iter_rows(named=True)
                   if _decl is not None and not _decl.is_empty() else []):
            _n = _posnum(_r.get("position"))
            if _n is not None:
                _reason = str(_r.get("declared_exclusion_reason") or "no reason recorded")
                _by_reason.setdefault((_acq(_r), _reason), set()).add(_n)
        #: One entry per (chamber, cell type): a panel's rows can repeat a
        #: chamber (the Depth query carries one row per correlation method), and
        #: the first `cells_per_frame_median` wins.
        _sparse: dict[str, dict[tuple[int, str], float]] = {}
        _coupled: dict[str, dict[tuple[int, str], float]] = {}
        for _r in (_out.iter_rows(named=True)
                   if _out is not None and not _out.is_empty() else []):
            _n = _posnum(_r.get("position"))
            if _n is None or (_acq(_r), _n) in _declared_keys:
                continue
            _cpf = _r.get("cells_per_frame_median")
            # Left for its PARTNER's count, not its own (`partner_below_min_cells`
            # with its own flag clear): not shown as a sparse chamber.
            _by_partner = bool(_r.get("partner_below_min_cells")) and not bool(
                _r.get("below_min_cells")
            )
            (_coupled if _by_partner else _sparse).setdefault(_acq(_r), {}).setdefault(
                (_n, str(_r.get("role") or _r.get("channel") or "?")),
                float(_cpf) if _cpf is not None else float("nan"),
            )
        _n_declared = sum(len(v) for v in _by_reason.values())
        _n_sparse = sum(len(v) for v in _sparse.values())
        _n_coupled = sum(len(v) for v in _coupled.values())
        _why = (
            "each experiment against its own `growth_analysis.min_cells_per_frame`, "
            "flagged `below_min_cells` in the database"
            if _basis in ("flag", "flag-no-partner") else
            f"`cells_per_frame_median` < {MIN_CELLS_PER_FRAME:g}, the default: this "
            "database predates the `below_min_cells` flag, so each experiment's own "
            "threshold is not known here; rebuild it with `friendchip growth-database`"
        )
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
                    "**Declared exclusions**: out of every stage's level statistics; "
                    "their per-position outputs keep them as the proof.\n\n"
                    "| Acquisition | Positions | Reason |\n|---|---|---|\n"
                    + "\n".join(
                        f"| {a} | {_ranges(ns)} | {_cell(why)} |"
                        for (a, why), ns in sorted(_by_reason.items())
                    )
                )
            if _sparse:
                _details.append(
                    f"**Sparse chambers**: {_why}.\n\n"
                    "| Acquisition | Chamber · cell type (cells/frame) |\n|---|---|\n"
                    + "\n".join(
                        f"| {a} | " + ", ".join(
                            f"{position_name(n)} {role.lower()} ({c:g})" if c == c
                            else f"{position_name(n)} {role.lower()}"
                            for (n, role), c in sorted(rows.items())
                        ) + " |"
                        for a, rows in sorted(_sparse.items())
                    )
                )
            if _coupled:
                _details.append(
                    "**Partner below the gate**: in a dose split a pair whose "
                    "either strain is below the threshold leaves for both (the "
                    "stages' coupled gate, `partner_below_min_cells`); the "
                    "chamber's own count is fine.\n\n"
                    "| Acquisition | Chamber · cell type (own cells/frame) |\n"
                    "|---|---|\n"
                    + "\n".join(
                        f"| {a} | " + ", ".join(
                            f"{position_name(n)} {role.lower()} ({c:g})" if c == c
                            else f"{position_name(n)} {role.lower()}"
                            for (n, role), c in sorted(rows.items())
                        ) + " |"
                        for a, rows in sorted(_coupled.items())
                    )
                )
            sparse_note = mo.vstack([
                mo.callout(mo.md(
                    "Left out of this panel: " + " · ".join(_parts) + "."
                ), kind="info"),
                mo.accordion({"Which, and why": mo.md("\n\n".join(_details))}),
            ], gap=0.3)
        elif _basis and _basis not in ("flag", "fallback", "flag-no-partner"):
            sparse_note = mo.callout(mo.md(
                f"**Sparse-cell gate not applied:** {_basis}. Every chamber is in this "
                "panel; rebuild the database after re-running `growth_analysis` on "
                "the members."
            ), kind="warn")
        else:
            sparse_note = mo.md("")
        #: Whatever was left out, a gate that ran on less than the warehouse's
        #: verdict says so. On `fallback` the rows carry no roles, so the coupled
        #: gate cannot run either.
        _warn = None
        if _basis == "fallback":
            _warn = (
                "**Sparse-cell gate at the default; coupled gate not applied:** this "
                "database predates `below_min_cells`, so each chamber was judged on "
                f"`cells_per_frame_median` < {MIN_CELLS_PER_FRAME:g}, the default, "
                "not on its experiment's own `growth_analysis.min_cells_per_frame`, "
                "and a chamber whose partner strain is below the gate is still in "
                "this panel. Rebuild it with `friendchip growth-database`."
            )
        elif _basis == "flag-no-partner":
            _warn = (
                "**Coupled gate not applied:** this database predates "
                "`partner_below_min_cells`, so a chamber whose partner strain is "
                "below the gate is still in this panel. Rebuild it with "
                "`friendchip growth-database`."
            )
        if _warn is not None:
            sparse_note = mo.vstack(
                [sparse_note, mo.callout(mo.md(_warn), kind="warn")], gap=0.3
            )
        return sparse_note

    return (left_out_note,)


@app.cell(hide_code=True)
def _(np, pl):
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

    def positive_baselines(base, keys, column="_z"):
        """`(kept, left_out)`: the rows of a level-0 table `base` (one per `keys`
        group, its mean in `column`) whose mean `positive_baseline` accepts —
        the only divisors a normalise may join — and `{group label: mean}` for
        the rest, for the panel to name."""
        ok = [positive_baseline(v) for v in base[column].to_list()]
        mask = pl.Series(ok, dtype=pl.Boolean)
        left_out = {
            " · ".join(str(r[k]) for k in keys): r[column]
            for r in base.filter(~mask).iter_rows(named=True)
        }
        return base.filter(mask), left_out

    return no_baseline_note, positive_baselines


@app.cell(hide_code=True)
def _(pl, position_name):
    # ── The dose ───────────────────────────────────────────────
    #
    # The Growth panel's x axis, its normalise and the Greulich curve read the
    # acquisitions' dose (`dose_factor` + `dose_value`, the warehouse's `cm`), never the
    # grouping `level`: the two may bind different factors. `levels_are_dose` and
    # `_NO_DOSE_REASON` are copies of `unified_explore.py`'s. The verdict over a
    # selection is that of `factors.resolve_pooled_dose`.
    # `TheStudyGrowthPanelReadsTheDoseTests` holds them.
    _NO_DOSE_REASON = (
        "no numeric dose axis is bound — a dose-response fit does not apply"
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

    def factor_axis_name(name) -> str:
        """`axis_from_factor_name(name).name`: a blank name and the default
        dose's aliases read as one factor, as `explore.py`'s copy reads them, so
        a grouping axis spelt one way and a dose spelt the other are one
        factor."""
        clean = str(name or "").strip()
        alias = not clean or clean.lower() in {"cm", "chloramphenicol"}  # lab-term-exempt: the default Cm axis alias
        return "Cm" if alias else clean

    #: `_helpers/plotting.CM_AXIS_LABEL` and the units `factors.KNOWN_UNITS` reads
    #: off a name's last `_` part, copied (a template cannot import FriendChip).
    _CM_UNIT = "µM"
    _CM_AXIS_LABEL = f"Chloramphenicol concentration ({_CM_UNIT})"
    _UNITS = {
        "um": "µM", "µm": "µM", "mm": "mM", "nm": "nM", "m": "M", "c": "°C",
        "k": "K", "min": "min", "h": "h", "s": "s", "percent": "%",
    }

    def factor_axis_label(name) -> str:
        """A factor's axis title as the stages draw it:
        `factors.axis_label(axis_from_factor_name(name))`, held to it by
        `TheStudyNotebookNamesTheAxisAsTheStageDoesTests`. ``Antibiotic_uM``
        reads ``Antibiotic (µM)``; a blank name, the default dose's aliases and
        a Cm in µM read the default dose's label.

        Args:
            name: The factor's name as an acquisition records it.
        """
        import re

        clean = str(name or "").strip()
        if factor_axis_name(clean) == "Cm":
            return _CM_AXIS_LABEL
        stem, _, tail = clean.rpartition("_")
        unit = _UNITS.get(tail.strip().lower().replace("\u03bc", "\u00b5"))
        quantity, unit = (stem, unit) if stem and unit else (clean, None)
        slug = re.sub(r"[^0-9a-zA-Z]+", "_", quantity.strip().lower()).strip("_")
        if slug == "cm" and unit in (None, _CM_UNIT):
            return _CM_AXIS_LABEL
        return f"{quantity} ({unit})" if unit else quantity

    def level_name(value) -> str:
        """A level as the stages' ticks spell it, `factors.level_group_label`:
        ``0`` and ``12`` for the stored ``0.0`` and ``12.0``, a text level as
        written, two distinct numbers never one name.

        Args:
            value: One level, as a number or its text.
        """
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

    def within_label(factor, level):
        """`"<factor>: <level>"` as one polars expression: the grouping level a
        dose curve is drawn within, `""` where there is none. The level is spelt
        by `level_name`, so a growth row's `5.0` and a stored fit's `5` name
        one level."""
        text = level.cast(pl.String).map_elements(
            level_name, return_dtype=pl.String, skip_nulls=True)
        return (
            pl.when(level.is_null()).then(pl.lit(""))
            .otherwise(factor.cast(pl.String) + ": " + text)
        )

    def name_fit_levels(fits, shown):
        """`fits` with each stored fit's grouping level named as the Growth
        panel draws its acquisition: `growth_model` fits one experiment per
        level of a grouping factor apart from the dose only where it has more
        than one, so an acquisition on ONE level stores its fit with no level
        while its points are drawn within `"<factor>: <level>"`. Such a fit
        takes that level's name; a fit with no level over an acquisition drawn
        within several levels, or none, keeps `""`. The name only: no number
        moves.

        `within_blank` is what to call a fit whose `within` is `""` where a
        panel names it beside levelled ones: "not grouped", or, for an
        acquisition the Growth panel does not draw (blank for its metric, no
        cells within its radius), that its level is unknown.

        Args:
            fits: One stored fit per row, with `replicate`, `strain_condition`
                and `within` (`within_label`'s name, `""` for none).
            shown: The Growth panel's acquisitions and the levels it draws
                them within (`replicate`, `strain_condition`, `within`), read
                before the normalise toggle drops a replicate.
        """
        keys = ["replicate", "strain_condition"]
        unknown = "level unknown (not in the Growth panel)"
        if fits is None or not {*keys, "within"} <= set(fits.columns):
            return fits
        if (
            shown is None or shown.is_empty()
            or not {*keys, "within"} <= set(shown.columns)
        ):
            return fits.with_columns(pl.lit(unknown).alias("within_blank"))
        tmp = [f"_fit_{k}" for k in keys]
        one = (
            shown.select(
                *[pl.col(k).cast(pl.String).alias(t) for k, t in zip(keys, tmp)],
                pl.col("within").cast(pl.String).fill_null(""),
            )
            .unique()
            .group_by(tmp)
            .agg(
                pl.col("within").first().alias("_fit_one"),
                pl.len().alias("_fit_n"),
                (pl.col("within") == "").any().alias("_fit_blank"),
            )
            .select(
                *tmp,
                pl.when((pl.col("_fit_n") == 1) & ~pl.col("_fit_blank"))
                .then(pl.col("_fit_one")).otherwise(pl.lit("")).alias("_fit_one"),
            )
        )
        return (
            fits.with_columns(
                *[pl.col(k).cast(pl.String).alias(t) for k, t in zip(keys, tmp)]
            )
            .join(one, on=tmp, how="left", maintain_order="left")
            .with_columns(
                pl.when(pl.col("within").fill_null("") == "")
                .then(pl.col("_fit_one").fill_null(""))
                .otherwise(pl.col("within"))
                .alias("within"),
                pl.when(pl.col("_fit_one").is_null()).then(pl.lit(unknown))
                .otherwise(pl.lit("not grouped")).alias("within_blank"),
            )
            .drop(*tmp, "_fit_one")
        )

    def dose_view(frame) -> dict:
        """The selection's dose axis: `{"frame", "dose", "factor", "reason"}`.

        `frame` is the panel's rows (`replicate`, `position`, `axis_factor`,
        `level`, `dose_factor`, `dose_value`). Where no acquisition binds a dose
        (or the database predates the columns), `dose` is False, `reason` None and
        the frame is returned as it came: the grouping level is the axis, as
        before. Where one does, the selection must bind ONE dose factor, every
        acquisition binding it and every position carrying a level, with a zero
        among them, as `growth_model` fits a study; otherwise `reason` says why
        in its words and no dose axis is drawn. Else the frame comes back on the
        dose: `dose` and `level` are the dose, `axis_factor` its factor, and
        `within` (`"<factor>: <level>"`, `""` for none) the grouping level when the
        acquisition groups by a factor apart from the dose, which the panel draws
        and normalises each curve within.
        """
        view = {"frame": frame, "dose": False, "factor": None, "reason": None}
        if frame is None or frame.is_empty() or "dose_factor" not in frame.columns:
            return view
        bound = frame.with_columns(
            pl.col("dose_factor").cast(pl.String).fill_null("")
            .str.strip_chars().alias("_factor")
        )
        if (bound["_factor"] == "").all():
            return view
        members: dict = {}
        missing: list = []
        for r in bound.select(
            ["replicate", "position", "_factor", "dose_value"]
        ).iter_rows(named=True):
            member = str(r["replicate"])
            members.setdefault(member, set()).add(r["_factor"])
            if r["_factor"] and r["dose_value"] is None:
                try:
                    where = f"{member}/{position_name(int(r['position']))}"
                except (TypeError, ValueError):
                    where = f"{member}/{r['position']}"
                if where not in missing:
                    missing.append(where)
        names = sorted({n for found in members.values() for n in found if n})
        unbound = sorted(m for m, found in members.items() if "" in found)
        reason = None
        if len(names) > 1:
            listing = "; ".join(
                f"{m}: {', '.join(sorted(n for n in found if n)) or 'none'}"
                for m, found in sorted(members.items())
            )
            reason = (
                "The selected acquisitions bind different dose factors "
                f"(analysis.factors.dose): {listing}. One dose-response curve "
                "through two treatments is not a comparison: select the "
                "acquisitions that bind the same dose."
            )
        elif unbound:
            reason = (
                _NO_DOSE_REASON + f" ({', '.join(unbound)}: no factor bound to "
                "analysis.factors.dose)"
            )
        elif missing:
            shown = ", ".join(missing[:10]) + (" …" if len(missing) > 10 else "")
            reason = (
                f"The dose factor {names[0]!r} has no level for {len(missing)} "
                f"position(s): {shown}. Complete the sample sheet, re-run "
                "growth_analysis and rebuild the database."
            )
        elif not levels_are_dose(bound["dose_value"].to_list()):
            reason = (
                f"the dose factor {names[0]!r} is not a dose (a Greulich fit needs "
                "ordered numeric levels including a zero, because every curve is "
                "normalised to the zero-dose mean)"
            )
        if reason is not None:
            return {**view, "factor": names[0] if len(names) == 1 else None,
                    "reason": reason}
        factor = names[0]
        # The grouping factor IS the dose where the two names are one factor
        # once case and the default dose's aliases are folded, as
        # `growth_model._grouping_factor_apart_from_dose` reads them; the
        # dose names above are compared as written, as `resolve_pooled_dose`
        # compares them.
        _fold = factor_axis_name(factor).casefold()
        same = [
            a for a in bound["axis_factor"].cast(pl.String).drop_nulls()
            .unique().to_list()
            if a != "(unbound)" and factor_axis_name(a).casefold() == _fold
        ]
        apart = ~pl.col("axis_factor").cast(pl.String).fill_null("(unbound)").is_in(
            ["(unbound)", *same]
        )
        on_dose = bound.drop("_factor").with_columns(
            pl.when(apart)
            .then(within_label(pl.col("axis_factor"), pl.col("level")))
            .otherwise(pl.lit(""))
            .alias("within"),
            pl.col("dose_value").map_elements(
                level_name, return_dtype=pl.String, skip_nulls=True).alias("level"),
            pl.col("dose_value").alias("dose"),
            pl.lit(factor).alias("axis_factor"),
        )
        return {"frame": on_dose, "dose": True, "factor": factor, "reason": None}

    return dose_view, factor_axis_label, level_name, name_fit_levels, within_label


@app.cell(hide_code=True)
def _(
    declared_out, dose_view, factor_axis_label, group_key, growth, has_dose_factor,
    iface_growth,
    left_out_note, metric_absent, metric_select, no_baseline_note,
    normalise_toggle, params_disagreement_note, pl, positive_baselines,
    radius_select, sel, sparse_out, variant_label, variant_select,
    whole_chamber_only_note,
):
    #: Per-replicate means, and the mean over what the comparison does NOT
    #: separate. Positions are collapsed first because they are media-coupled
    #: technical replicates; nothing else is collapsed unless `compare_select`
    #: says to pool it.
    if radius_select.value and variant_select.value:
        _cond, _variant = radius_select.value, list(variant_select.value)
        growth_src = (
            iface_growth.filter(
                iface_growth["interface_variant"].is_in(_variant)
                & (iface_growth["distance_condition"] == _cond)
            ) if iface_growth is not None and not iface_growth.is_empty() else None
        )
        # The tokens of one option share one label, whichever channel is whose.
        growth_scope = f"cells within {_cond} ({variant_label(_variant[0])})"
        _out, _basis = sparse_out["iface"]
        if _out is not None and not _out.is_empty():
            _out = _out.filter(
                _out["interface_variant"].is_in(_variant)
                & (_out["distance_condition"] == _cond)
            )
        _decl = declared_out["iface"]
        if _decl is not None and not _decl.is_empty():
            _decl = _decl.filter(
                _decl["interface_variant"].is_in(_variant)
                & (_decl["distance_condition"] == _cond)
            )
    else:
        growth_src = growth
        growth_scope = "whole chamber"
        _out, _basis = sparse_out["whole"]
        _decl = declared_out["whole"]
    sparse_note = left_out_note(sel(_out), sel(_decl), _basis)
    _d = sel(growth_src)
    params_note = params_disagreement_note(
        _d, say_missing=True, pooled=group_key(growth_src) != "replicate"
    )
    _key = group_key(growth_src)
    #: The chosen metric, missing: from the table outright, or for some of the
    #: selected acquisitions (a member analysed before the column existed holds
    #: NULL). Said above the chart, never drawn as "nothing matches" — and the
    #: acquisitions lacking it drop out of THIS metric only.
    _metric = metric_select.value
    _table = (
        "interface_growth_data" if radius_select.value and variant_select.value
        else "growth_data"
    )
    metric_gap_note = (
        whole_chamber_only_note() if _table == "interface_growth_data" else ""
    )
    if metric_gap_note:
        pass
    elif _table in metric_absent:
        metric_gap_note = (
            f"⚠️ _`{_metric}` is not in `{_table}`"
            + (": this database was built by an older FriendChip, which kept only "
               "the two reported rates near a partner. Rebuild it with `friendchip "
               "growth-database`, or choose a reported rate._"
               if _table == "interface_growth_data" else
               ": this database was built before `growth_analysis` wrote it. "
               "Re-run `growth_analysis` on the members and rebuild the "
               "database._")
        )
    elif (
        _d is not None and not _d.is_empty()
        and _metric not in ("growth_rate", "growth_rate_all_windows")
    ):
        _have = _d.group_by(["strain_condition", "replicate"]).agg(
            pl.col("value").is_not_null().any().alias("_has")
        )
        _lacking = sorted(
            f"{r['strain_condition']} {r['replicate']}"
            for r in _have.filter(~pl.col("_has")).iter_rows(named=True)
        )
        if _lacking:
            metric_gap_note = (
                f"⚠️ _`{_metric}` is blank for {len(_lacking)} of {_have.height} "
                f"selected acquisitions ({', '.join(_lacking)}): analysed before "
                "the column existed, so they are left out of this metric. Re-run "
                "`growth_analysis` on them and rebuild the database._"
            )
    axis_numeric = True
    axis_mixed = False
    axis_title = "Dose"
    #: Why the selection has no dose axis though an acquisition binds a dose
    #: (`dose_view`'s reason), said on the panel; "" when it has one or none
    #: binds a dose. `pre_dose_note` says the database cannot tell.
    dose_note = ""
    pre_dose_note = ""
    #: The replicates the normalise could not divide, named on the panel
    #: whatever else it draws (all of them left out draws nothing).
    baseline_note = ("", "")
    #: Each acquisition and the grouping levels it is drawn within, read
    #: before the normalise toggle drops a replicate without a usable
    #: baseline, so a stored fit's name does not hang on that toggle
    #: (`name_fit_levels`).
    acquisition_levels = pl.DataFrame()
    if _d is None or _d.is_empty():
        per_rep = mean_over_reps = pl.DataFrame()
        growth_shown = pl.DataFrame()
    else:
        #: The x axis is the bound DOSE wherever the selection has one, the
        #: grouping level drawn within it as `within`. Judged
        #: before rows without a grouping level go: an acquisition grouped by
        #: nothing still has its dose.
        _view = dose_view(_d.filter(_d["value"].is_not_null()))
        _d = _view["frame"]
        _d = _d.filter(_d["level"].is_not_null())
        if "within" not in _d.columns:
            _d = _d.with_columns(pl.lit("").alias("within"))
        if "cell_group" in _d.columns:
            # Each replicate's mean and its dose-0 divisor are per cell type: a
            # channel holding two is its two groups from here on.
            _d = _d.with_columns(pl.col("cell_group").alias("channel"))
        dose_note = _view["reason"] or ""
        growth_shown = _d
        if _d.is_empty():
            per_rep = mean_over_reps = pl.DataFrame()
        else:
            # Numeric only when EVERY level in the selection reads as a number: one
            # medium name among doses is a mixed selection, not a dose axis. And a
            # number is only a COORDINATE when every selected acquisition varies the
            # SAME quantity: two configurations binding different factors that both
            # spell levels 0/5 are not at the same dose, so a mixed selection is drawn
            # per level, never on a shared numeric axis. On the dose,
            # `axis_factor` is the dose's factor, one by `dose_view`'s verdict.
            _axis_factors = sorted({
                str(a) for a in _d["axis_factor"].drop_nulls().unique().to_list()
            }) if "axis_factor" in _d.columns else []
            axis_mixed = len(_axis_factors) > 1
            # A selection where an acquisition binds a dose but which has no dose
            # axis is drawn per grouping level, never as a number to normalise
            # or fit: the grouping level is not the dose.
            axis_numeric = (
                _d["dose"].null_count() == 0 and not axis_mixed and not dose_note
            )
            # Each factor named as the stages' axes name it.
            axis_title = (
                " / ".join(factor_axis_label(a) for a in _axis_factors)
                if _axis_factors else "Dose"
            )
            if not has_dose_factor and axis_numeric:
                pre_dose_note = (
                    "_This database predates `experiments.dose_factor`, so the "
                    "grouping level is drawn as the dose, which is right only "
                    "where each acquisition binds `analysis.factors.group_by` "
                    "and `analysis.factors.dose` to one factor. Rebuild it with "
                    "`friendchip growth-database`._"
                )
            _rep_keys = [
                "replicate", "strain_condition", "experiment_group", "channel",
                "organism", "axis_factor", "within", "level", "dose",
            ]
            per_rep = _d.group_by(_rep_keys).agg(
                pl.col("value").mean().alias("value")
            )
            acquisition_levels = per_rep.select(
                ["replicate", "strain_condition", "within"]
            ).unique()
            if normalise_toggle.value and axis_numeric:
                # Each curve divides by its OWN dose-0 mean: a replicate's,
                # within its grouping level where it groups apart from the dose,
                # as `growth_model` normalises each (channel, level) fit.
                _bkeys = ["replicate", "strain_condition", "channel", "within"]
                # Only a finite, positive zero-dose mean divides: a
                # negative one would reverse the order of the doses.
                _base, _left = positive_baselines(
                    per_rep.filter(pl.col("dose") == 0)
                    .select([*_bkeys, pl.col("value").alias("_z")]),
                    _bkeys,
                )
                _left.update({
                    " · ".join(str(v) for v in _k): None
                    for _k in per_rep.select(_bkeys).unique()
                    .join(per_rep.filter(pl.col("dose") == 0).select(_bkeys),
                          on=_bkeys, how="anti")
                    .rows()
                })
                baseline_note = no_baseline_note(
                    _left, axis_title,
                    "The replicates listed are left out of this normalised view.",
                )

                def _normalise(frame):
                    return (
                        frame.join(_base, on=_bkeys, how="inner")
                        .with_columns((pl.col("value") / pl.col("_z")).alias("value"))
                        .drop("_z")
                        .drop_nulls("value")
                    )

                per_rep = _normalise(per_rep)
                # The POSITION points share this y-axis, so they must share the
                # divisor. They were drawn RAW against normalised means: a
                # replicate whose baseline is 0.2 h⁻¹ got a mean of 1.0 with its
                # own points still at 0.2, which reads as the observations
                # disagreeing with the summary rather than as two units on one
                # axis. A row whose replicate has no usable
                # baseline is dropped here exactly as it is from the means,
                # rather than surviving in the other unit.
                growth_shown = _normalise(growth_shown)
            # The mean is per ORGANISM: a channel can pool two strains. And per
            # AXIS FACTOR: a level of one quantity is not a level of another.
            _mean_keys = (
                ["organism", "axis_factor", "within", "level", "dose"]
                + ([_key] if _key and _key != "replicate" else [])
                + (["replicate"] if _key == "replicate" else [])
            )
            mean_over_reps = (
                per_rep.group_by(_mean_keys)
                .agg(
                    pl.col("value").mean().alias("mean"),
                    (pl.col("value").std() / pl.len().sqrt()).alias("sem"),
                    pl.len().alias("n_replicates"),
                )
                .with_columns(
                    (pl.col("mean") - pl.col("sem").fill_null(0)).alias("lo"),
                    (pl.col("mean") + pl.col("sem").fill_null(0)).alias("hi"),
                )
                .sort(_mean_keys)
            )
    return (
        acquisition_levels, axis_mixed, axis_numeric, axis_title, baseline_note,
        dose_note, growth_scope, growth_shown, growth_src, mean_over_reps,
        metric_gap_note, params_note, per_rep, pre_dose_note, sparse_note,
    )


@app.cell(hide_code=True)
def _(
    alt,
    axis_mixed,
    axis_numeric,
    axis_title,
    dose_note,
    fade,
    figure,
    group_key,
    growth_font,
    growth_scope,
    growth_shown,
    legend_toggle,
    level_x,
    live,
    mean_over_reps,
    metric_select,
    mo,
    normalise_toggle,
    organism_color,
    per_rep,
    pl,
    points_toggle,
    radius_select,
    replicates_toggle,
    selection_note,
    split_name,
):
    if mean_over_reps.is_empty():
        growth_chart = mo.md("*Nothing matches the current selection.*")
        growth_note = ""
    else:
        _normalised = normalise_toggle.value and axis_numeric
        _y = ("Normalised growth rate" if _normalised
              else f"{metric_select.value} (h⁻¹)")
        _key = group_key(per_rep)

        def _x():
            # A dose is a quantity; a medium or a strain pairing is a name. The
            # nominal encoding comes from `level_x`, the one door, so its sort and
            # its wrapped ticks hold across every layer. The title NAMES the bound
            # factor — a generic "Dose" over a mixed selection is the claim that
            # two different quantities share one coordinate.
            return (alt.X("dose:Q", title=axis_title) if axis_numeric
                    else level_x(axis_title if axis_mixed else "Level"))

        #: The grouping level a dose curve is drawn within (`dose_view`), when
        #: an acquisition groups by a factor apart from the dose: each level is
        #: its own line, never joined to another level's at the same dose.
        _within = "within" in per_rep.columns and bool((per_rep["within"] != "").any())
        _tip = ["experiment_group", "strain_condition", "replicate", "organism",
                "channel", *(["within"] if _within else []), "level", "value"]
        # The organisms drawn, from the rows that carry each one's role.
        _colour = organism_color(growth_shown.join(
            per_rep.select("organism").unique(), on="organism", how="semi"))
        _sel = legend_toggle("organism")
        # EVERY replicate is drawn, always — the faint traces are not a garnish
        # on the mean, they are the reason a corpus database is worth building.
        # `detail` keeps one line per replicate without spending a colour on it,
        # so colour stays free for the comparison the user asked for.
        _rep_base = alt.Chart(per_rep).encode(
            x=_x(), y=alt.Y("value:Q", title=_y), color=_colour,
            detail=alt.Detail(["replicate:N", "strain_condition:N", "within:N"]),
            tooltip=_tip, opacity=fade(_sel, 0.4),
        )
        _reps = (
            _rep_base.mark_line(point=True, strokeDash=[4, 3], strokeWidth=1.2)
            if axis_numeric else
            _rep_base.mark_point(size=40)
        )
        #: What separates the means: the Compare key and the grouping level,
        #: one series column naming both, so neither takes the other's channel.
        _parts = (
            ([_key] if _key and _key != "replicate" else [])
            + (["within"] if _within else [])
        )
        _series_title = " · ".join(
            "grouping level" if c == "within" else c.replace("_", " ") for c in _parts
        )

        def _with_series(frame):
            if not _parts or not set(_parts) <= set(frame.columns):
                return frame
            return frame.with_columns(
                pl.concat_str(
                    [
                        # An acquisition grouped by nothing says so, never a blank.
                        pl.col(c).cast(pl.String).fill_null("")
                        .replace("", "not grouped") if c == "within"
                        else pl.col(c).cast(pl.String).fill_null("")
                        for c in _parts
                    ],
                    separator=" · ",
                ).alias("series")
            )

        _means = _with_series(mean_over_reps)
        _enc = {}
        if _key == "replicate":
            _enc["detail"] = alt.Detail(
                ["replicate:N", *(["within:N"] if _within else [])]
            )
        if _parts:
            # A dash pattern separates LINES; points need a shape, and a nudge
            # so two groups at one level do not sit on top of each other. The
            # legend is wide enough to show the level at the end of a long name.
            _legend = alt.Legend(labelLimit=420, titleLimit=420)
            if axis_numeric:
                _enc["strokeDash"] = alt.StrokeDash(
                    "series:N", title=_series_title, legend=_legend
                )
            else:
                _enc["shape"] = alt.Shape("series:N", title=_series_title,
                                          legend=_legend)
                _enc["xOffset"] = alt.XOffset("series:N")
        # Hidden, the replicates still shape the mean and its SEM; only the
        # faint traces go, and the chart title says so.
        _layers = [_reps] if replicates_toggle.value else []
        if points_toggle.value and not growth_shown.is_empty():
            _layers.append(
                alt.Chart(_with_series(growth_shown))
                .mark_circle(size=16)
                .encode(
                    x=_x(), y=alt.Y("value:Q", title=_y), color=_colour,
                    tooltip=_tip + ["position"], opacity=fade(_sel, 0.35),
                    **({"xOffset": _enc["xOffset"]} if "xOffset" in _enc else {}),
                )
            )
        _layers.append(
            alt.Chart(_means).mark_errorbar().encode(
                x=_x(), y=alt.Y("lo:Q", title=_y), y2="hi:Q",
                color=_colour, opacity=fade(_sel), **_enc,
            )
        )
        _mean_base = alt.Chart(_means).encode(
            x=_x(), y=alt.Y("mean:Q", title=_y), color=_colour, opacity=fade(_sel),
            tooltip=[c for c in ("experiment_group", "strain_condition", "replicate",
                                 "organism", "within", "level", "mean", "sem",
                                 "n_replicates")
                     if c in _means.columns and (c != "within" or _within)],
            **_enc,
        )
        _layers.append(
            _mean_base.mark_line(point=alt.OverlayMarkDef(size=90), strokeWidth=3)
            if axis_numeric else
            _mean_base.mark_point(size=140, filled=True)
        )
        growth_chart = figure(live(alt.layer(*_layers).properties(
            width="container", height=380,
            title=(
                f"{split_name()}, {growth_scope} — every replicate, and the "
                "mean over them"
                if replicates_toggle.value else
                f"{split_name()}, {growth_scope} — mean over replicates (± SEM), "
                "traces hidden"
            ),
        ), _sel), f"growth_{growth_scope}_{split_name()}", growth_font)
        _notes = []
        if normalise_toggle.value and not axis_numeric:
            _notes.append(
                "_Normalise skipped: "
                + ("the selection has no dose axis (above), and a grouping level "
                   "is not a dose to divide by its zero._"
                   if dose_note else
                   "the selection mixes acquisitions that vary DIFFERENT factors "
                   f"({axis_title}), so there is no shared zero to divide by._"
                   if axis_mixed else
                   "the selection's axis is categorical, so there is no zero dose "
                   "to divide by._")
            )
        elif axis_mixed:
            _notes.append(
                f"_Mixed axes ({axis_title}): the levels are drawn per name and "
                "never averaged across factors: a 0 of one quantity is not a 0 "
                "of another._"
            )
        # `auto` resolves its OWN radius per level, so the population behind each
        # point is a different one; the producer records that as
        # `cross_level_comparable = False`. A connected curve over it
        # reads as one population measured at several doses.
        if str(radius_select.value) == "auto":
            _radii = (
                sorted({
                    (str(r["organism"]), str(r["level"]),
                     round(float(r["radius_microns"]), 1))
                    for r in growth_shown.iter_rows(named=True)
                    if r.get("radius_microns") is not None
                })
                if not growth_shown.is_empty()
                and "radius_microns" in growth_shown.columns else []
            )
            _notes.append(
                "⚠️ _**auto** resolves a radius per level, so each point is over a "
                "differently defined population. Do not compare levels, or "
                "normalise to level 0: pick a fixed radius (5/10/15 µm) for "
                "that._"
                + ("\n\nResolved radii: "
                   + ", ".join(f"{o} {lv} = {r} µm" for o, lv, r in _radii) + "."
                   if _radii else "")
            )
        growth_note = "\n\n".join(_notes)
    return growth_chart, growth_note


@app.cell(hide_code=True)
def _(
    acquisition_levels,
    alt,
    axis_mixed,
    axis_numeric,
    axis_title,
    curve_font,
    dose_note,
    fade,
    figure,
    fit_columns,
    group_expr,
    has,
    legend_toggle,
    live,
    mean_over_reps,
    metric_token,
    mo,
    name_fit_levels,
    named_channel_sql,
    no_stored_fit_note,
    normalise_toggle,
    np,
    organism_color,
    pl,
    q,
    replicate_expr,
    sel,
    split_name, split_sql, whole_sql, within_label,
):
    #: The FITTED Greulich curve over the same points, evaluated from the stored
    #: parameters rather than refitted here — one source of truth, and a curve a
    #: reader can compare against `greulich_model_fit_*.png` on disk. Only on the
    #: normalised view, which is the quantity the model is fitted to, and only on
    #: a numeric axis, which is the only kind the model is defined on.
    #: Must match `growth_model._greulich_roots` exactly — this is a COPY,
    #: because a standalone notebook cannot import FriendChip. The imaginary
    #: test is RELATIVE to each candidate's magnitude; this copy used an
    #: absolute 1e-9, which has no scale and can reject a genuine root of size
    #: ~1, so the same stored parameters could evaluate differently here and on
    #: disk. Kept in step by a parity test in the maintainers' suite.
    def _greulich_z(doses, ic50, lambda0_star):
        """Normalised growth z at ``doses``: 1 at dose 0, else the largest real
        root in [0, 1] of z³ − z² + (λ²/4 + (c / (2·IC50))·λ)·z − λ²/4, NaN where
        there is none."""
        grid = np.atleast_1d(np.asarray(doses, dtype=float))
        z = np.full(grid.shape, np.nan)
        quarter = 0.25 * lambda0_star**2
        for i, c in enumerate(grid):
            if c == 0.0:
                z[i] = 1.0
                continue
            r = np.roots([1.0, -1.0, quarter + (c / (2 * ic50)) * lambda0_star, -quarter])
            size = np.maximum(np.abs(r), 1e-12)
            real = r.real[np.abs(r.imag) / size < 1e-6]
            inside = real[(real >= 0.0) & (real <= 1.0)]
            if inside.size:
                z[i] = inside.max()
        return z

    # Joined to `experiments` and narrowed through `sel`, so the curve belongs
    # to the acquisitions on the chart above — one per replicate and channel.
    _channel, _channel_join = named_channel_sql("f")
    fits_for_curve = sel(q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, "
        f"{_channel} as channel, f.channel as cell_group, "
        "try_cast(f.IC50 as double) ic50, "
        # The fit's own grouping level: an experiment varying a factor apart
        # from the dose (a medium) has one fit per level, each its
        # own curve; NULL on a fit across the whole experiment.
        + ("cast(f.level as varchar) as level, " if "level" in fit_columns
           else "cast(null as varchar) as level, ")
        # The factor that level is a level OF, so the curve's legend names it as
        # the Growth panel names its `within`.
        + ("coalesce(nullif(f.axis_factor, ''), nullif(e.group_by_factor, ''), "
           "'level') as level_factor, " if "axis_factor" in fit_columns
           else "coalesce(nullif(e.group_by_factor, ''), 'level') as level_factor, ")
        + "try_cast(f.lambda0_star as double) l0, f.status "
        "from growth_model_fits f join experiments e using (experiment_id) "
        f"{_channel_join} where {split_sql('f.split')} and f.model_metric = '{metric_token()}' "
        f"and {whole_sql('f', 'growth_model_fits')} "
        "and e.dq_trustworthy is not false"
    )) if has("growth_model_fits", "experiments") and metric_token() else None
    if fits_for_curve is not None and {"level", "level_factor"} <= set(
        fits_for_curve.columns
    ):
        fits_for_curve = name_fit_levels(
            fits_for_curve.with_columns(
                within_label(pl.col("level_factor"), pl.col("level")).alias("within")
            ),
            acquisition_levels,
        )

    if metric_token() is None:
        # Not "no stored fit for this selection": the runner never fits this
        # metric, so no selection would have one.
        curve_chart = mo.md(no_stored_fit_note())
    elif not axis_numeric:
        # Said, never a blank: with acquisitions of different factors selected
        # the panel rendered empty and gave no reason.
        curve_chart = mo.md(
            "_No fitted Greulich curve: "
            + ("the selection has no dose axis (said above)._" if dose_note
               else "the selection mixes acquisitions that vary different factors "
               f"({axis_title}), so there is no shared dose axis to draw one on._"
               if axis_mixed
               else f"the selection's axis ({axis_title}) is categorical, and the "
               "model is defined on a dose._")
        )
    elif not normalise_toggle.value:
        curve_chart = mo.md(
            "_Tick **Normalise** to overlay the fitted Greulich curve: the model "
            "is fitted to the normalised quantity._"
        )
    elif (
        fits_for_curve is None or fits_for_curve.is_empty()
        or mean_over_reps.is_empty()
    ):
        curve_chart = mo.md("_No stored Greulich fit for this selection and split._")
    else:
        _grid = np.linspace(0.0, float(mean_over_reps["dose"].max() or 1.0), 120)
        #: An acquisition on ONE level of a factor apart from the dose is fitted
        #: across the experiment, so its stored fit carries no level while the
        #: Growth panel draws its points within that level: `name_fit_levels`
        #: (above) gives its curve that one level's name, never "not grouped"
        #: beside them. A fit with no level over an acquisition
        #: showing several keeps "not grouped". The name only: the fit and the
        #: means are as stored.
        _rows = []
        _refused = 0
        for r in fits_for_curve.iter_rows(named=True):
            if r["ic50"] is None or r["l0"] is None or not np.isfinite(r["ic50"]):
                continue
            # `growth_model` writes a status per fit and its own figure draws
            # only the usable ones; a refused or unconstrained fit reaching this
            # curve unlabelled is the same shape as the ℓ_s panel's — a refusal
            # rendered as a measurement. `unconstrained`
            # keeps its curve there, so it keeps it here, dashed like the rest;
            # a `refused`/`skipped` one does not.
            if str(r.get("status") or "").startswith(("refused", "skipped")):
                _refused += 1
                continue
            for d, v in zip(_grid, _greulich_z(_grid, r["ic50"], r["l0"]), strict=True):
                _rows.append({"replicate": r["replicate"], "channel": r["channel"],
                              "organism": r["organism"],
                              "strain_condition": r["strain_condition"],
                              "within": r.get("within") or "",
                              "within_blank": r.get("within_blank") or "not grouped",
                              "dose": float(d), "fitted": float(v)})
        _csel = legend_toggle("organism")
        #: One curve per (replicate, grouping level): a dash per level, named
        #: by its factor, so two media's curves of one replicate are neither
        #: joined nor told apart by tooltip alone. A fit with no level keeps the
        #: one dash.
        _by_level = any(r["within"] for r in _rows)
        if _by_level:
            # An acquisition grouped by nothing says so, never a blank entry,
            # and one the Growth panel does not draw says its level is unknown.
            for r in _rows:
                r["within"] = r["within"] or r["within_blank"]
        _dash = (
            {"strokeDash": alt.StrokeDash("within:N", title="Grouping level")}
            if _by_level else {}
        )
        _refusal_note = mo.md(
            f"_{_refused} stored fit(s) were refused by the monotonicity, "
            "dose-response or lack-of-fit guard, and have no curve. The data "
            "do not follow the model's shape._"
        ) if _refused else mo.md("")
        # The note rides BOTH outcomes: "some fits were refused" is exactly as
        # much a finding when the others drew fine.
        _body = mo.md("_No channel in this selection has a usable fit._") if not _rows else figure(live(
            alt.Chart(pl.DataFrame(_rows))
            .mark_line(strokeWidth=2, **({} if _by_level else {"strokeDash": [6, 3]}))
            .encode(
                # The dose the fits were made on, named as the Growth panel names
                # its axis; the grid runs to that panel's largest dose.
                x=alt.X("dose:Q", title=axis_title),
                y=alt.Y("fitted:Q", title="Normalised growth rate"),
                color=organism_color(fits_for_curve),
                detail=alt.Detail(["replicate:N", "strain_condition:N", "within:N"]),
                tooltip=["replicate", "organism", "strain_condition", "within", "dose",
                         "fitted"],
                opacity=fade(_csel),
                **_dash,
            )
            .properties(width="container", height=300,
                        title="The fitted Greulich curve per replicate, from the "
                              "stored parameters"),
            _csel,
        ), f"greulich_curve_{split_name()}", curve_font)
        curve_chart = mo.vstack([_refusal_note, _body])
    return (curve_chart,)


@app.cell(hide_code=True)
def _(
    baseline_note, curve_chart, dose_note, growth, growth_chart, growth_note,
    growth_mixed_note, growth_shown, metric_gap_note, mo, params_note,
    pre_dose_note, selection_note, sparse_note,
):
    growth_panel = mo.vstack([
        mo.md("""
        Mean growth per dose: a faint trace per acquisition, the bold line their
        mean, and bars for the SEM **across replicates**. A categorical axis has
        points and no line.

        Normalising divides each replicate by its own dose-0 mean. **Cells
        within** (sidebar) keeps only the cells near a partner. **Restrict which
        cell types** then takes both there, or only the auxotroph.
        """),
        mo.md("_No `growth_data`. Rebuild the database._")
        if growth is None or growth.is_empty() else mo.md(""),
        mo.md(metric_gap_note) if metric_gap_note else mo.md(""),
        mo.callout(mo.md(
            f"**No dose axis for this selection:** {dose_note} The grouping "
            "levels are drawn by name instead; nothing is normalised or fitted."
        ), kind="warn") if dose_note else mo.md(""),
        mo.md(pre_dose_note) if pre_dose_note else mo.md(""),
        sparse_note,
        growth_mixed_note,
        params_note,
        mo.callout(mo.vstack([
            mo.md(baseline_note[0]),
            mo.accordion({"Which, with the zero-dose mean": mo.md(baseline_note[1])}),
        ]), kind="warn") if baseline_note[0] else mo.md(""),
        growth_chart,
        mo.md(growth_note) if growth_note else mo.md(""),
        mo.md(selection_note(growth_shown)),
        curve_chart,
    ])
    return (growth_panel,)


@app.cell(hide_code=True)
def _(
    fit_columns, group_expr, has, metric_token, named_channel_sql, q,
    replicate_expr, whole_sql,
):
    #: None when `growth_model` fits no model on the chosen metric — the panel
    #: says so (`no_stored_fit_note`) rather than querying a token that matches
    #: nothing and reporting an empty selection.
    #: ONE metric — the sidebar's. The panel says "one point per acquisition"
    #: and drew two, the positive-only and the signed fit, separable only in a
    #: tooltip.
    _channel, _channel_join = named_channel_sql("f")
    fits = q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, e.date, e.microscope, "
        f"e.experiment_id, {_channel} as channel, f.channel as cell_group, "
        "f.split, f.model_metric, f.status, "
        # One fit per level of a grouping factor apart from the dose, NULL on a
        # fit across the whole experiment, and the factor it is a
        # level OF, so the chart names it as the curve panel does.
        + ("cast(f.level as varchar) as level, " if "level" in fit_columns
           else "cast(null as varchar) as level, ")
        + ("coalesce(nullif(f.axis_factor, ''), nullif(e.group_by_factor, ''), "
           "'level') as level_factor, " if "axis_factor" in fit_columns
           else "coalesce(nullif(e.group_by_factor, ''), 'level') as level_factor, ")
        + "try_cast(f.IC50 as double) as ic50, "
        "try_cast(f.lambda0_star as double) as lambda0_star, "
        # The potency, and the runner's own flag for it past the top dose: read,
        # never re-derived from the dose axis here. NULL = not recorded (an
        # older fit, or one that never halved), which is not "false".
        + ("try_cast(f.half_inhibition_dose as double) as half_dose, "
           if "half_inhibition_dose" in fit_columns
           else "cast(null as double) as half_dose, ")
        + ("try_cast(cast(f.half_inhibition_dose_extrapolated as varchar) "
           "as boolean) as half_dose_extrapolated "
           if "half_inhibition_dose_extrapolated" in fit_columns
           else "cast(null as boolean) as half_dose_extrapolated ")
        + "from growth_model_fits f join experiments e using (experiment_id) "
        f"{_channel_join} where f.model_metric = '{metric_token()}' "
        f"and {whole_sql('f', 'growth_model_fits')} "
        "and e.dq_trustworthy is not false "
        "order by replicate, f.channel"
    ) if has("growth_model_fits", "experiments") and metric_token() else None
    return (fits,)


@app.cell(hide_code=True)
def _(
    acquisition_levels, alt, fade, figure, fits, font_px, ic50_font,
    legend_toggle, live, metric_token, mo, name_fit_levels, no_stored_fit_note,
    organism_color, pl, sel, selection_note, split_name, unoffered_note, within_label,
):
    _d = sel(fits)
    #: The grouping level a fit is drawn within, `"<factor>: <level>"`, named
    #: as the curve panel names it (`within_label`); "" on a fit across the
    #: whole experiment. An acquisition on ONE level, which
    #: `growth_model` fits across the experiment, takes that level's name
    #: (`name_fit_levels`), as its curve does.
    if _d is not None and {"level", "level_factor"} <= set(_d.columns):
        _d = name_fit_levels(
            _d.with_columns(
                within_label(pl.col("level_factor"), pl.col("level")).alias("within")
            ),
            acquisition_levels,
        )
    #: How many plotted potencies the runner flagged past the top dose, and how
    #: many fits carry no flag at all, from a table written before the flag
    #: existed.
    _n_half_beyond = 0
    _n_half_unflagged = 0
    _n_half_refused = 0
    if metric_token() is None:
        ic50_chart = mo.md(no_stored_fit_note())
        fit_status_table = pl.DataFrame()
    elif _d is None or _d.is_empty():
        ic50_chart = mo.md("*Nothing matches the current selection.*")
        fit_status_table = pl.DataFrame()
    else:
        # The potency is the half-inhibition dose, not `IC50`. That column is Greulich's
        # scale IC50*, equal to the half dose only at rho = 1, and the two can rank
        # strains in opposite orders. IC50* and rho stay in the tooltip and
        # table. A hollow point is the runner's own flag: a
        # dose past the highest one applied. A refused fit's half dose is left off the
        # chart, counted, and kept in the table.
        _refused = (
            pl.col("status").cast(pl.String).fill_null("")
            .str.starts_with("refused")
            | pl.col("status").cast(pl.String).fill_null("")
            .str.starts_with("skipped")
            | pl.col("status").cast(pl.String).fill_null("")
            .str.starts_with("fit failed")
        )
        _n_half_refused = int(
            _d.filter(pl.col("half_dose").is_not_null() & _refused).height
        )
        _f = _d.filter(pl.col("half_dose").is_not_null() & ~_refused).with_columns(
            pl.when(pl.col("half_dose_extrapolated").is_null())
            .then(pl.lit("not recorded"))
            .when(pl.col("half_dose_extrapolated"))
            .then(pl.lit("extrapolated past the top dose"))
            .otherwise(pl.lit("within the doses tested"))
            .alias("half_dose_verdict")
        )
        _n_half_beyond = int(
            (_f["half_dose_verdict"] == "extrapolated past the top dose").sum()
        )
        _n_half_unflagged = int((_f["half_dose_verdict"] == "not recorded").sum())
        _isel = legend_toggle("organism")
        _tip = ["experiment_group", "strain_condition", "replicate", "organism",
                "channel", "within", "model_metric", "status", "half_dose",
                "half_dose_verdict", "ic50", "lambda0_star"]
        #: Each level's fit beside the others within its acquisition. An
        #: offset draws no legend, so each point is named by a label above it.
        _levels = "within" in _f.columns and bool((_f["within"] != "").any())
        if _levels:
            # A fit grouped by nothing beside levelled ones says so, never a
            # blank label, as the curve panel's legend says it;
            # `within_blank` holds the words (`name_fit_levels`).
            _f = _f.with_columns(
                pl.when(pl.col("within") == "").then(pl.col("within_blank"))
                .otherwise(pl.col("within")).alias("within")
            )
        _offset = {"xOffset": alt.XOffset("within:N")} if _levels else {}

        def _points(frame, filled):
            return (
                alt.Chart(frame)
                .mark_point(size=90, filled=filled, strokeWidth=1.6)
                .encode(
                    x=alt.X("replicate:N", title="Acquisition"),
                    y=alt.Y("half_dose:Q", title="Half-inhibition dose"),
                    color=organism_color(_f),
                    shape=alt.Shape("strain_condition:N", title="Configuration"),
                    tooltip=_tip,
                    opacity=fade(_isel),
                    **_offset,
                )
            )

        def _level_labels(frame):
            # ONE label per (acquisition, level), above its highest point: a
            # label per point overprinted where two organisms' fits sit close.
            _top = frame.group_by(["replicate", "within"]).agg(
                pl.col("half_dose").max()
            )
            return (
                alt.Chart(_top)
                .mark_text(dy=-12, fontSize=font_px(10, ic50_font), color="#888888")
                .encode(
                    x=alt.X("replicate:N", title="Acquisition"),
                    y=alt.Y("half_dose:Q", title="Half-inhibition dose"),
                    text="within:N", **_offset,
                )
            )

        _beyond = _f.filter(
            pl.col("half_dose_verdict") == "extrapolated past the top dose"
        )
        _within = _f.filter(
            pl.col("half_dose_verdict") != "extrapolated past the top dose"
        )
        _layers = [
            *([_points(_within, True)] if _within.height else []),
            *([_points(_beyond, False)] if _beyond.height else []),
            *([_level_labels(_f)] if _levels and _f.height else []),
        ]
        ic50_chart = mo.md(
            "_No half-inhibition dose in this split: no stored fit halves "
            "growth within 10× the top dose, or the database predates the "
            "column (rebuild it with `friendchip growth-database`). IC50\\* is "
            "in the table below._"
        ) if not _layers else figure(live(
            alt.layer(*_layers).properties(
                width="container", height=340,
                title="Half-inhibition dose per acquisition — the spread IS the "
                      "reproducibility; hollow = past the top dose",
            ),
            _isel,
        ), f"half_inhibition_dose_per_acquisition_{metric_token()}_{split_name()}",
            ic50_font)
        # Every fit, named — including the refusals, which are findings, and a
        # fit whose curve never halves (no half dose; IC50* still stated).
        _table_levels = (
            "within" in _d.columns and bool((_d["within"].fill_null("") != "").any())
        )
        fit_status_table = (
            _d.with_columns(
                pl.when(pl.col("within") == "").then(pl.col("within_blank"))
                .otherwise(pl.col("within")).alias("within")
                if _table_levels else pl.col("within"),
                pl.when(pl.col("half_dose_extrapolated").is_null())
                .then(pl.lit(None, dtype=pl.String))
                .when(pl.col("half_dose_extrapolated"))
                .then(pl.lit("extrapolated past the top dose"))
                .otherwise(pl.lit("within the doses tested"))
                .alias("half_dose_verdict")
            )
            .select(["experiment_group", "strain_condition", "replicate", "organism",
                     "channel", "within", "model_metric", "status", "half_dose",
                     "half_dose_verdict", "ic50", "lambda0_star"])
            .sort(["experiment_group", "strain_condition", "organism", "replicate"])
        )
    fits_panel = mo.vstack([
        mo.md("""
        One point per acquisition: the **half-inhibition dose**, at which the
        fitted curve halves growth. An acquisition fitted per level of another
        factor has a point per level, named `<factor>: <level>`. **Hollow = past
        the highest dose tested.**

        Refused fits, and curves that never halve within 10× the top dose, are
        only in the table. Its `ic50` is not the potency.
        """),
        mo.md(f"_No `growth_model_fits` rows for `{metric_token()}`. Run "
              "`friendchip growth_model --config <config>` on each member, then "
              "rebuild the database._")
        if metric_token() is not None and (fits is None or fits.is_empty())
        else mo.md(""),
        ic50_chart,
        mo.md(
            f"⚠️ _{_n_half_beyond} plotted half-inhibition dose(s) lie past the "
            "highest dose tested (hollow)._"
        ) if _n_half_beyond else mo.md(""),
        mo.md(
            f"_{_n_half_unflagged} plotted fit(s) carry no extrapolation flag: their "
            "tables predate it, so compare the dose with the top dose yourself, or "
            "re-run `friendchip growth_model --config <config>` on their members "
            "and rebuild the database._"
        ) if _n_half_unflagged else mo.md(""),
        mo.md(
            f"_{_n_half_refused} fit(s) `growth_model` refused carry a half dose as a "
            "diagnostic only; they are left off the chart and listed in the table._"
        ) if _n_half_refused else mo.md(""),
        mo.md(selection_note(_d)) if metric_token() is not None else mo.md(""),
        mo.md(unoffered_note(fits)),
        fit_status_table if fit_status_table.height else mo.md(""),
    ])
    return (fits_panel,)


@app.cell(hide_code=True)
def _(
    declared_out, iface_growth, radius_select, sparse_out, variant_label,
    variant_select,
):
    #: The Interface panel draws the rows the Growth panel draws at a distance:
    #: `iface_growth`, already through `leave_declared` / `leave_sparse`, so a
    #: sparse, coupled-out or declared-excluded chamber leaves both panels and
    #: `iface_panel` names it. It ran its own query before, and
    #: its box plots and level means kept those chambers. `level` stays TEXT and
    #: `dose` its numeric reading, and the metric is the sidebar's
    #: **Growth metric** (`value`); only the names change here. A
    #: failed query is an empty frame without columns, kept as it is.
    iface = (
        iface_growth.rename({"value": "growth_rate", "split_label": "split"})
        if iface_growth is not None
        and {"value", "split_label"} <= set(iface_growth.columns)
        else iface_growth
    )
    #: The VARIANT follows the sidebar's *Restrict which cell types*: the same
    #: choice the Growth panel is drawn with, so the two panels cannot
    #: disagree. Every distance condition of that variant is shown side by
    #: side — the across-radius comparison is this panel's point. Whole
    #: chamber (no radius chosen, so no cell-type choice) shows the first
    #: variant. `iface_variant` is the list of TOKENS of one role layout (both
    #: channel orders of it in a legacy table), as the sidebar's option carries.
    #: The variants on offer are read from the rows the gates left out too, so a
    #: variant whose every chamber left is still chosen, drawn empty and named.
    _by_label: dict[str, list[str]] = {}
    _frames = (iface, sparse_out["iface"][0], declared_out["iface"])
    for _v in sorted({
        str(s) for _f in _frames
        if _f is not None and "interface_variant" in _f.columns
        for s in _f["interface_variant"].to_list() if s
    }):
        _by_label.setdefault(variant_label(_v), []).append(_v)
    _chosen = list(variant_select.value or []) if radius_select.value else []
    _match = [toks for toks in _by_label.values() if set(toks) & set(_chosen)]
    iface_variant = (
        None if not _by_label
        else (_match[0] if _match else next(iter(_by_label.values())))
    )
    return iface, iface_variant


@app.cell(hide_code=True)
def _(
    alt, declared_out, figure, iface, iface_columns, iface_font, iface_variant,
    left_out_note, legend_toggle, level_x, live_boxplot, metric_select,
    mixed_plate_note, mo, organism_color, params_disagreement_note, pl, sel,
    selection_note,
    sparse_out, split_name, variant_label, whole_chamber_only_note,
):
    _sel = sel(iface)
    #: What the gates took out of this panel's rows: the chosen
    #: variant at every distance it draws, narrowed to the selection as the
    #: chart is. A chamber out at several distances is named once.
    _iface_out, _iface_basis = sparse_out["iface"]
    _iface_decl = declared_out["iface"]
    if iface_variant is not None:
        _iface_out, _iface_decl = (
            _f.filter(_f["interface_variant"].is_in(iface_variant))
            if _f is not None and not _f.is_empty() else _f
            for _f in (_iface_out, _iface_decl)
        )
    #: Judged on the frame `iface_means` averages; empty when none.
    _params_note = mo.md("")
    if whole_chamber_only_note():
        iface_chart = mo.md(whole_chamber_only_note())
        iface_means = pl.DataFrame()
    elif iface_columns and metric_select.value not in iface_columns:
        # Said, not drawn as "nothing matches": the table carries the two
        # reported rates only, whatever the selection.
        iface_chart = mo.md(
            f"⚠️ _`{metric_select.value}` is not in `interface_growth_data`: this "
            "database was built by an older FriendChip, which kept only the two "
            "reported rates near a partner. Rebuild it with `friendchip "
            "growth-database`, or pick **positive only** or **all windows, signed** "
            "as the growth metric._"
        )
        iface_means = pl.DataFrame()
    elif _sel is None or _sel.is_empty() or iface_variant is None:
        iface_chart = mo.md("*Nothing matches the current selection.*")
        iface_means = pl.DataFrame()
    else:
        _d = _sel.filter(
            _sel["interface_variant"].is_in(iface_variant)
            & _sel["growth_rate"].is_not_null()
        )
        # Only the encoded columns travel: every column of the frame is
        # serialised into the chart, and these are the heaviest rows in the
        # notebook (1.23 MB for one variant over 27 experiments, 0.37 MB with
        # four columns — measured 2026-09-13).
        _bsel = legend_toggle("organism")
        iface_chart = mo.md("_Nothing for that combination._") if _d.is_empty() else figure(
            live_boxplot(
                _d.select(["level", "growth_rate", "organism", "channel",
                           "distance_condition"]),
                _bsel,
                # `level_x` is the one door — nominal always, so a medium name
                # keeps its own tick instead of casting to null.
                x=level_x(),
                y=alt.Y("growth_rate:Q",
                        title=f"{metric_select.value} (h⁻¹)"),
                color=organism_color(_d),
            )
            # A FACET cannot take width="container" — the child needs a fixed
            # width for the columns to lay out — so widen the child instead.
            .properties(height=300, width=230)
            .facet(column=alt.Column("distance_condition:N", title="Distance condition")),
            f"interface_growth_{split_name()}", iface_font,
        )
        # Mean per REPLICATE first, then across replicates — positions are
        # media-coupled technical replicates, so pooling them would weight an
        # acquisition by how many chambers it happened to have.
        _params_note = params_disagreement_note(_d)
        iface_means = (
            _d.group_by(["strain_condition", "distance_condition", "organism",
                         "level", "replicate"])
            .agg(pl.col("growth_rate").mean().alias("per_replicate"))
            .group_by(["strain_condition", "distance_condition", "organism", "level"])
            .agg(
                pl.col("per_replicate").mean().alias("mean"),
                pl.col("per_replicate").std().alias("sd"),
                pl.len().alias("n_replicates"),
            )
            .sort(["strain_condition", "distance_condition", "organism", "level"])
        ) if not _d.is_empty() else pl.DataFrame()
    iface_panel = mo.vstack([
        mo.md("""
        Growth rates of only the cells near a partner, from each experiment's
        interface scopes, with the replicates side by side.

        - **Both cell types at the interface**: each strain's cells near the other.
        - **Prototroph whole chamber + auxotroph at the interface**: every
          prototroph cell, beside the auxotroph's cells near it (only where the
          sample sheet names the roles).
        """),
        mo.md(
            f"*Drawn: **{variant_label(iface_variant[0])}**, "
            "with every distance side by side. Pick a **Cells within** radius in "
            "the sidebar to choose it with **Restrict which cell types**.*"
        ) if iface_variant is not None else mo.md(
            "_No interface rows: the members' `growth_analysis` wrote no "
            "`interface_<R>um` scope (no `proximity` table), or this database was "
            "built before it carried the interface scopes. Run `proximity` and "
            "`growth_analysis` on the members, then rebuild the database._"
        ),
        iface_chart,
        mo.md(selection_note(_sel)),
        left_out_note(sel(_iface_out), sel(_iface_decl), _iface_basis),
        mixed_plate_note(iface_variant),
        _params_note,
        iface_means if iface_means.height else mo.md(""),
    ])
    return (iface_panel,)


@app.cell(hide_code=True)
def _(group_expr, has, named_channel_sql, q, replicate_expr):
    _channel, _channel_join = named_channel_sql("m")
    screening = q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, e.experiment_id, "
        f"{_channel} as channel, m.channel as cell_group, m.split, "
        "try_cast(m.level as varchar) as level, "
        "try_cast(m.screening_length_um as double) as l_s_microns, "
        "try_cast(m.r_squared as double) as r_squared, "
        "m.identifiable, m.fit_status "
        "from interaction_model_fits m join experiments e using (experiment_id) "
        f"{_channel_join} where e.dq_trustworthy is not false"
    ) if has("interaction_model_fits", "experiments") else None
    return (screening,)


@app.cell(hide_code=True)
def _(
    alt, fade, figure, legend_toggle, level_x, live, ls_font, mo, pl, screening, sel,
    selection_note, split_name, unoffered_note,
):
    _s = sel(screening)
    if _s is None or _s.is_empty():
        ls_chart = mo.md("*Nothing matches the current selection.*")
        ls_refused = 0
    else:
        #: `interaction_model` keeps a finite ℓ_s beside `identifiable = 0` for a
        #: fit it REFUSED — a flat or absent signal that railed the length to a
        #: bound. Its own figure draws those as faded hollow markers, distinct
        #: from the measurements; this panel drew every non-null value as an
        #: ordinary filled point with the verdict reachable only in a tooltip, so
        #: a refusal read as a length. The verdict is the runner's,
        #: read off the column — re-deriving a gate in a reader is how a refused
        #: value gets believed. No `identifiable` column at all (a summary
        #: written before the gate existed) is "unknown", not "accepted".
        _d = _s.filter(_s["l_s_microns"].is_not_null())
        if not _d.is_empty():
            _d = _d.with_columns(
                # A null `identifiable` is UNKNOWN, not refused: the column is
                # present but this row's verdict is missing, which is a
                # different statement from "the fit was rejected".
                (pl.col("identifiable").cast(pl.Float64, strict=False) > 0)
                .alias("_ident")
                if "identifiable" in _d.columns
                else pl.lit(None, dtype=pl.Boolean).alias("_ident")
            ).with_columns(
                pl.when(pl.col("_ident").is_null()).then(pl.lit("unknown"))
                .when(pl.col("_ident")).then(pl.lit("measured"))
                .otherwise(pl.lit("refused (not identifiable)"))
                .alias("verdict")
            )
        _lsel = legend_toggle("replicate")
        _tip = ["experiment_group", "strain_condition", "replicate", "organism",
                "level", "l_s_microns", "r_squared", "verdict", "fit_status"]
        _colour = alt.Color(
            # Not an organism, so not `organism_color()` — but still pinned, or the
            # same acquisition takes a different colour in each panel.
            "replicate:N", title="Acquisition",
            scale=alt.Scale(scheme="tableau10"),
        )
        _accepted = _d.filter(pl.col("verdict") == "measured") if not _d.is_empty() else _d
        _other = _d.filter(pl.col("verdict") != "measured") if not _d.is_empty() else _d
        ls_refused = 0 if _d.is_empty() else _other.height
        _layers = []
        if not _accepted.is_empty():
            _layers.append(
                alt.Chart(_accepted).mark_point(size=70, filled=True).encode(
                    opacity=fade(_lsel, 0.8), x=level_x(),
                    y=alt.Y("l_s_microns:Q", title="ℓ_s (µm)",
                            scale=alt.Scale(type="log")),
                    color=_colour,
                    shape=alt.Shape("organism:N", title="Organism"),
                    tooltip=_tip,
                )
            )
        if not _other.is_empty():
            # Hollow and faint: shown for transparency, never as a measurement.
            _layers.append(
                alt.Chart(_other)
                .mark_point(size=70, filled=False, strokeWidth=1.2)
                .encode(
                    opacity=fade(_lsel, 0.3), x=level_x(),
                    y=alt.Y("l_s_microns:Q", title="ℓ_s (µm)",
                            scale=alt.Scale(type="log")),
                    color=_colour,
                    shape=alt.Shape("organism:N", title="Organism"),
                    tooltip=_tip,
                )
            )
        ls_chart = mo.md("_No usable ℓ_s._") if not _layers else figure(live(
            alt.layer(*_layers).properties(
                width="container", height=340,
                title="Screening length per acquisition (log scale) — "
                      "hollow = the fit was refused",
            ),
            _lsel,
        ), f"screening_length_{split_name()}", ls_font)
    ls_panel = mo.vstack([
        mo.md("""
        ℓ_s is the distance over which a donor's leaked metabolite still
        supports growth. Each acquisition has one fit per channel and level.

        **Filled = a measurement. Hollow = a fit `interaction_model` refused**:
        its ℓ_s is a bound the optimiser reached, not a length. A value that
        changes tenfold between replicates is a fit artefact too.
        """),
        ls_chart,
        mo.md(
            f"⚠️ _{ls_refused} of the plotted fits were refused or carry no "
            "verdict (hollow markers). There, ℓ_s could not be measured._"
        ) if ls_refused else mo.md(""),
        mo.md(selection_note(_s)),
        mo.md(unoffered_note(screening)),
    ])
    return (ls_panel,)


@app.cell(hide_code=True)
def _(
    cell_group_sql, group_expr, growth_columns, has, leave_declared, leave_sparse,
    position_gate_sql, q, replicate_expr,
):
    #: Growth per FIXED partner-fraction bin at each distance condition's radius —
    #: `growth_radius_analysis` writes one row per (position, channel, level,
    #: bin) into `distance/<condition>/`, because the per-cell table behind the
    #: density panels is gigabytes per split and no reader can open it. Fixed
    #: edges (0.1 wide) are what let replicates be averaged bin by bin.
    _pf_gate, _pf_join = position_gate_sql("p")
    _pf_group, _pf_group_join = cell_group_sql("p")
    pf_bins = q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, "
        f"p.channel, {_pf_group} as cell_group, "
        "p.split, p.distance_condition, p.position, "
        "try_cast(p.level as varchar) as level, "
        "try_cast(p.partner_fraction_bin as integer) as bin, "
        "try_cast(p.partner_fraction_lo as double) as pf_lo, "
        "try_cast(p.partner_fraction_hi as double) as pf_hi, "
        "try_cast(p.condition_radius_microns as double) as radius_um, "
        "try_cast(p.n as double) as n, "
        "try_cast(p.growth_rate_mean as double) as growth_rate, "
        f"{_pf_gate} "
        "from partner_fraction_bins p join experiments e using (experiment_id) "
        f"{_pf_join} {_pf_group_join} "
        "where e.dq_trustworthy is not false"
    ) if has("partner_fraction_bins", "experiments") else None
    #: The same sparse gate Growth applies, through its one door: the table is
    #: keyed by position, so the chamber's verdict joins on. Said on the panel.
    pf_bins, pf_declared = leave_declared(pf_bins, growth_columns)
    pf_bins, pf_out, pf_basis = leave_sparse(pf_bins, growth_columns)
    pf_left_out = (pf_out, pf_declared, pf_basis)
    return pf_bins, pf_left_out


@app.cell(hide_code=True)
def _(mo, pf_bins, radius_select):
    #: The distance condition the curve is drawn at. Starts on the sidebar's
    #: *Cells within* radius when one is chosen (it is the same set of
    #: conditions), else `auto`, else the first; a panel control because the
    #: question here is "at which radius is the neighbourhood measured", not
    #: "which cells are kept".
    _conds = (
        sorted({str(c) for c in pf_bins["distance_condition"].to_list() if c})
        if pf_bins is not None and not pf_bins.is_empty() else []
    )
    _start = (
        radius_select.value if radius_select.value in _conds
        else "auto" if "auto" in _conds
        else (_conds[0] if _conds else None)
    )
    pf_condition_select = (
        mo.ui.dropdown(options=_conds, value=_start, label="Distance condition")
        if _conds else None
    )
    #: Bins with fewer cells than this are dropped per position before any
    #: averaging: the extreme bins (a neighbourhood that is ALL partner) hold a
    #: handful of cell-frames and their means are noise that would sit on the
    #: same line as bins holding thousands.
    pf_min_n = mo.ui.number(start=1, stop=10000, step=1, value=20, label="Min cells per bin")
    return pf_condition_select, pf_min_n


@app.cell(hide_code=True)
def _(
    alt, fade, figure, group_key, left_out_note, legend_toggle, live, mo,
    organism_color, params_disagreement_note, pf_bins, pf_condition_select, pf_font,
    pf_left_out, pf_min_n, pl, replicates_toggle, sel, selection_note, split_name,
):
    _b = sel(pf_bins)
    _pf_out, _pf_decl, _pf_basis = pf_left_out
    #: No TABLE is a different state from no MATCH: the first needs the stage
    #: re-run and the database rebuilt, and saying "nothing matches" twice
    #: over it sent the reader to the sidebar.
    _absent = pf_bins is None or pf_bins.is_empty()
    if _absent:
        pf_chart = mo.md("")
        pf_table = pl.DataFrame()
    elif _b is None or _b.is_empty() or pf_condition_select is None:
        pf_chart = mo.md("*Nothing matches the current selection.*")
        pf_table = pl.DataFrame()
    else:
        _d = _b.filter(
            (_b["distance_condition"] == pf_condition_select.value)
            & _b["growth_rate"].is_not_null()
            & (_b["n"] >= float(pf_min_n.value))
        ).with_columns(((pl.col("pf_lo") + pl.col("pf_hi")) / 2).alias("pf_mid"))
        _k = group_key(_d)
        _trace = ["organism", "level"] + ([_k] if _k and _k != "replicate" else [])
        if _d.is_empty():
            pf_chart = mo.md("_Nothing for that combination._")
            pf_table = pl.DataFrame()
        else:
            # Positions first — a per-position bin mean is one chamber's
            # reading, and chambers are technical replicates — then the
            # per-replicate means are averaged with SEM bars, the depth
            # profile's shape. `dict.fromkeys`: the compare key may already BE
            # strain_condition, and polars refuses a duplicated group key.
            _by_rep = _d.group_by(
                list(dict.fromkeys(_trace + ["pf_mid", "replicate", "strain_condition"]))
            ).agg(pl.col("growth_rate").mean().alias("value"), pl.col("n").sum().alias("cells"))
            _agg = (
                _by_rep.group_by(
                    _trace + ["pf_mid"] + (["replicate"] if _k == "replicate" else [])
                )
                .agg(
                    pl.col("value").mean().alias("growth_rate"),
                    (pl.col("value").std() / pl.len().sqrt()).alias("sem"),
                    pl.len().alias("n_replicates"),
                    pl.col("cells").sum().alias("cells"),
                )
                .with_columns(
                    (pl.col("growth_rate") - pl.col("sem").fill_null(0)).alias("lo"),
                    (pl.col("growth_rate") + pl.col("sem").fill_null(0)).alias("hi"),
                )
                .sort(_trace + ["pf_mid"])
            )
            _by_rep = _by_rep.with_columns(pl.col("level").cast(pl.String))
            _agg = _agg.with_columns(pl.col("level").cast(pl.String))
            _fsel = legend_toggle("organism")
            _colour = organism_color(_d)
            _x = alt.X("pf_mid:Q", title="Partner fraction (bin centre)",
                       scale=alt.Scale(domain=[0, 1]))
            _y = "Growth rate (h⁻¹)"
            _multi = _agg["level"].n_unique() > 1
            _enc = {"strokeDash": alt.StrokeDash("level:N", title="Level")} if _multi else {}
            _layers = []
            if replicates_toggle.value:
                _layers.append(
                    alt.Chart(_by_rep)
                    .mark_line(point=True, strokeWidth=1.2)
                    .encode(
                        x=_x, y=alt.Y("value:Q", title=_y), color=_colour,
                        detail=alt.Detail(["replicate:N", "strain_condition:N", "level:N"]),
                        opacity=fade(_fsel, 0.35),
                        tooltip=["organism", "strain_condition", "replicate", "level",
                                 "pf_mid", "value", "cells"],
                        **_enc,
                    )
                )
            _detail = alt.Detail([f"{_k}:N"] if _k else [])
            _layers.append(
                alt.Chart(_agg)
                .mark_errorbar()
                .encode(x=_x, y=alt.Y("lo:Q", title=_y), y2="hi:Q", color=_colour,
                        detail=_detail, opacity=fade(_fsel))
            )
            _layers.append(
                alt.Chart(_agg)
                .mark_line(point=True, strokeWidth=2.5)
                .encode(
                    x=_x, y=alt.Y("growth_rate:Q", title=_y), color=_colour,
                    detail=_detail, opacity=fade(_fsel),
                    tooltip=[c for c in ("organism", "level", _k or "organism", "pf_mid",
                                         "growth_rate", "sem", "n_replicates", "cells")
                             if c in _agg.columns],
                    **_enc,
                )
            )
            pf_chart = figure(
                live(
                    alt.layer(*_layers).properties(
                        width="container", height=360,
                        title="Growth against partner fraction at "
                              f"{pf_condition_select.value}",
                    ),
                    _fsel,
                ),
                f"partner_fraction_{pf_condition_select.value}_{split_name()}",
                pf_font,
            )
            pf_table = _agg.select(
                [c for c in _trace + ["pf_mid", "growth_rate", "sem", "n_replicates", "cells"]
                 if c in _agg.columns]
            )
    pf_panel = mo.vstack([
        mo.md("""
        Growth against the share of the other strain around a cell, in bins of
        0.1, averaged per chamber and then per acquisition. Compare a channel's
        curve across splits and levels.

        In a packed chamber the partner fraction is nearly `1 − own`. It carries
        the density confound that the *Interaction range* partials remove.
        """),
        mo.hstack([pf_condition_select, pf_min_n], justify="start", gap=1.5)
        if pf_condition_select is not None else mo.md(
            "_No `partner_fraction_bins`: `growth_radius_analysis` has not run on "
            "the members, or an older FriendChip ran it. Run it on them, then rebuild "
            "the database._"
        ),
        pf_chart,
        mo.md("" if _absent else selection_note(_b)),
        left_out_note(sel(_pf_out), sel(_pf_decl), _pf_basis),
        params_disagreement_note(_b, pooled=group_key(_b) != "replicate"),
        pf_table if pf_table.height else mo.md(""),
    ])
    return (pf_panel,)


@app.cell(hide_code=True)
def _(
    cell_group_sql, group_expr, growth_columns, has, leave_declared, leave_sparse,
    named_channel_sql, position_gate_sql, q, replicate_expr, whole_sql,
):
    #: Quality filter on every table here (as Growth). The sparse gate only
    #: where the table has a position to judge: `depth_correlations` joins the
    #: chamber's verdict, through the same door as Growth; `depth_profiles` is
    #: per level and cannot be gated (the panel says so).
    _channel, _channel_join = named_channel_sql("d")
    _gate_sel, _gate_join = position_gate_sql("d", _channel)
    _group, _group_join = cell_group_sql("d", _channel)
    depth = q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, "
        f"{_channel} as channel, {_group} as cell_group, d.split, "
        "d.position, d.correlation_method, "
        "try_cast(d.level as varchar) as level, "
        "try_cast(d.correlation as double) as correlation, "
        "try_cast(d.correlation_p as double) as correlation_p, "
        f"{_gate_sel} "
        "from depth_correlations d join experiments e using (experiment_id) "
        f"{_channel_join} {_gate_join} {_group_join} "
        f"where {whole_sql('d', 'depth_correlations')} "
        "and e.dq_trustworthy is not false"
    ) if has("depth_correlations", "experiments") else None
    depth, _depth_decl = leave_declared(depth, growth_columns)
    depth, _depth_out, _depth_basis = leave_sparse(depth, growth_columns)
    depth_left_out = (_depth_out, _depth_decl, _depth_basis)
    profile = q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, "
        f"{_channel} as channel, d.channel as cell_group, d.split, "
        "try_cast(d.level as varchar) as level, "
        "try_cast(d.depth_bin_center_um as double) as depth_um, "
        "try_cast(d.mean_growth_rate as double) as mean_growth_rate, "
        "try_cast(d.sem_growth_rate as double) as sem_growth_rate, "
        "try_cast(d.n_observations as double) as n_observations "
        "from depth_profiles d join experiments e using (experiment_id) "
        f"{_channel_join} where {whole_sql('d', 'depth_profiles')} "
        "and e.dq_trustworthy is not false"
    ) if has("depth_profiles", "experiments") else None
    return depth, depth_left_out, profile


@app.cell(hide_code=True)
def _(mo, profile):
    #: The levels a depth profile can be drawn for — all by default; narrowing
    #: to one is how the depth shape at a single dose is read cleanly.
    _levels = (
        sorted({str(v) for v in profile["level"].to_list() if v is not None})
        if profile is not None and not profile.is_empty() else []
    )
    depth_level_select = mo.ui.multiselect(
        options=_levels, value=_levels, label="Levels",
    )
    return (depth_level_select,)


@app.cell(hide_code=True)
def _(
    alt, depth, depth_font, depth_left_out, depth_level_select, fade, figure,
    group_key, left_out_note, legend_toggle, live, live_boxplot, mo, organism_color,
    params_disagreement_note, pl, profile, profile_font, replicates_toggle, sel,
    selection_note, split_name, unoffered_note,
):
    _dep = sel(depth)
    _dep_out, _dep_decl, _dep_basis = depth_left_out
    if _dep is None or _dep.is_empty():
        depth_chart = mo.md("*Nothing matches the current selection.*")
    else:
        # One row per POSITION, so this is a distribution per acquisition rather
        # than a point: a relation between growth and depth that holds shows the
        # same sign in most chambers.
        _d = _dep.filter(_dep["correlation"].is_not_null())
        _dsel = legend_toggle("organism")
        depth_chart = mo.md("_No usable depth correlation._") if _d.is_empty() else figure(
            live_boxplot(
                _d.select(["replicate", "correlation", "organism", "channel"]),
                _dsel,
                x=alt.X("replicate:N", title="Acquisition"),
                y=alt.Y("correlation:Q", title="Growth vs depth correlation"),
                color=organism_color(_d),
                size=16,
            )
            .properties(
                width="container", height=340,
                title="Growth-vs-depth correlation per chamber",
            ),
            f"depth_correlation_{split_name()}", depth_font,
        )

    _p = sel(profile)
    if _p is None or _p.is_empty():
        profile_chart = mo.md("*Nothing matches the current selection.*")
    else:
        # Mean per REPLICATE first, then across them, so a date with more
        # chambers does not weigh more — positions are technical replicates.
        # One line per (organism, level, compare key): a line that ignored the
        # key ran through every strain pair's point in turn and zig-zagged;
        # pooling across pairs is what "nothing" asks for.
        _pd = _p.filter(
            _p["mean_growth_rate"].is_not_null()
            & _p["level"].is_in(list(depth_level_select.value))
        )
        _k = group_key(_pd)
        _trace = ["organism", "level"] + ([_k] if _k and _k != "replicate" else [])
        if _pd.is_empty():
            profile_chart = mo.md("_Nothing for that combination._")
        else:
            # The Growth panel's shape, along depth: one
            # faint trace per acquisition, the bold line the per-organism mean
            # with SEM bars; colour is the organism and a dash pattern the level.
            # `dict.fromkeys`: the compare key may already BE strain_condition,
            # and polars refuses a duplicated group key.
            _by_rep = _pd.group_by(
                list(dict.fromkeys(_trace + ["depth_um", "replicate", "strain_condition"]))
            ).agg(pl.col("mean_growth_rate").mean().alias("value"))
            _agg = (
                _by_rep.group_by(
                    _trace + ["depth_um"] + (["replicate"] if _k == "replicate" else [])
                )
                .agg(
                    pl.col("value").mean().alias("growth_rate"),
                    (pl.col("value").std() / pl.len().sqrt()).alias("sem"),
                    pl.len().alias("n_replicates"),
                )
                .with_columns(
                    (pl.col("growth_rate") - pl.col("sem").fill_null(0)).alias("lo"),
                    (pl.col("growth_rate") + pl.col("sem").fill_null(0)).alias("hi"),
                )
                .sort(_trace + ["depth_um"])
            )
            _by_rep = _by_rep.with_columns(pl.col("level").cast(pl.String))
            _agg = _agg.with_columns(pl.col("level").cast(pl.String))
            _psel = legend_toggle("organism")
            # From the UNAGGREGATED frame: `organism_color` needs organism AND
            # channel to pick the hue family, and `_agg` no longer carries channel.
            _colour = organism_color(_pd)
            _x = alt.X("depth_um:Q", title="Depth from the chamber opening (µm)")
            _y = "Mean growth rate (h⁻¹)"
            _multi = _agg["level"].n_unique() > 1
            _enc = {"strokeDash": alt.StrokeDash("level:N", title="Level")} if _multi else {}
            _layers = []
            if replicates_toggle.value:
                _layers.append(
                    alt.Chart(_by_rep)
                    .mark_line(point=True, strokeWidth=1.2)
                    .encode(
                        x=_x, y=alt.Y("value:Q", title=_y), color=_colour,
                        detail=alt.Detail(["replicate:N", "strain_condition:N", "level:N"]),
                        opacity=fade(_psel, 0.35),
                        tooltip=["organism", "strain_condition", "replicate", "level",
                                 "depth_um", "value"],
                        **_enc,
                    )
                )
            _layers.append(
                alt.Chart(_agg).mark_errorbar().encode(
                    x=_x, y=alt.Y("lo:Q", title=_y), y2="hi:Q", color=_colour,
                    opacity=fade(_psel),
                    detail=alt.Detail(["level:N"] + ([f"{_k}:N"] if _k else [])),
                )
            )
            _layers.append(
                alt.Chart(_agg)
                .mark_line(point=alt.OverlayMarkDef(size=70), strokeWidth=3)
                .encode(
                    x=_x, y=alt.Y("growth_rate:Q", title=_y), color=_colour,
                    detail=alt.Detail(([f"{_k}:N"] if _k else []) or ["organism:N"]),
                    opacity=fade(_psel),
                    tooltip=[c for c in ("organism", "level", _k or "organism",
                                         "depth_um", "growth_rate", "sem",
                                         "n_replicates") if c in _agg.columns],
                    **_enc,
                )
            )
            profile_chart = figure(live(alt.layer(*_layers).properties(
                width="container", height=380,
                title="Growth along depth — every replicate, and the per-organism "
                      "mean (± SEM)",
            ), _psel), f"depth_profile_{split_name()}", profile_font)
    depth_panel = mo.vstack([
        mo.md("""
        Depth is the distance from the chamber opening. Each box is the
        growth-depth correlation of one acquisition's positions; a relation that
        holds keeps its sign between replicates.
        """),
        depth_chart,
        mo.md(selection_note(_dep)),
        mo.md(unoffered_note(depth)),
        left_out_note(sel(_dep_out), sel(_dep_decl), _dep_basis),
        params_disagreement_note(
            _dep,
            # The box plot is one box per acquisition; only the profile below pools.
            pooled=_p is not None and not _p.is_empty()
            and group_key(_p) != "replicate",
        ),
        mo.md("""
        ### The depth profile

        Growth rate against distance from the opening, in **µm**: a faint trace
        per acquisition, the bold line the mean per organism with SEM bars, and
        a dash pattern per level. It shows whether growth changes steadily with
        depth or only further in. A correlation, being one number, cannot show
        that.
        """),
        mo.md("_No `depth_profiles`. Run `growth_depth_analysis` on the members._")
        if profile is None or profile.is_empty() else mo.md(""),
        depth_level_select,
        profile_chart,
        mo.md(selection_note(_p)),
        mo.md(unoffered_note(profile)),
        mo.md(
            "_The sparse-cell gate does not apply to the profile: it is stored per "
            "level, with no position to judge. Acquisitions whose data-quality "
            "verdict is untrustworthy are left out of both views._"
        ),
    ])
    return (depth_panel,)


@app.cell(hide_code=True)
def _():
    #: Two-sided 95% t quantiles by degrees of freedom; 1.96 past 30. The
    #: notebook declares no scipy, and a CI over three acquisitions needs t.
    #: One table for both time-course panels (Cell size, Growth over time).
    T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
            7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179,
            13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101,
            19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064,
            25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042}
    return (T975,)


@app.cell(hide_code=True)
def _(position_name):
    def chambers_by_acquisition(df):
        """``(how many, "20260101 (Pos02, Pos05); 20260102 (Pos01)")``: the
        chambers of a frame, each once, under their acquisition.

        Both time-course panels (Cell size, Growth over time) name what has no
        hours with it.

        Args:
            df: Rows with ``replicate`` and ``position``.
        """
        pairs = (
            df.select("replicate", "position").unique()
            .sort(["replicate", "position"]).rows()
        )
        where: dict = {}
        for rep, pos in pairs:
            try:
                name = position_name(int(float(pos)))
            except (TypeError, ValueError):
                name = str(pos)
            where.setdefault(str(rep), []).append(name)
        return len(pairs), "; ".join(
            f"{rep} ({', '.join(names)})" for rep, names in where.items())

    return (chambers_by_acquisition,)


# ─── Cell size over time ───────────────────────────────────────────
@app.cell(hide_code=True)
def _(has, mo, q):
    #: The panel's own controls. The time ORIGIN is a choice because frame
    #: numbers and split starts differ between acquisitions: the split start is
    #: always known, the last medium switch only where a member declares a
    #: condition timeline (`movies.timelapse_labels`), so it is offered only
    #: when some row carries it.
    _cols = set(q(
        "select column_name from information_schema.columns "
        "where table_name = 'single_cell_size_time'"
    ).get_column("column_name").to_list()) if has("single_cell_size_time") else set()
    _switch_rows = int(q(
        "select count(*) as n from single_cell_size_time "
        "where try_cast(hours_since_switch as double) is not null"
    )["n"][0]) if "hours_since_switch" in _cols else 0
    #: The switch is the DEFAULT where it is known: a split's analysis window
    #: can start hours after its medium arrived, and that lag differs between
    #: acquisitions, so
    #: counting from the split start lines them up at different exposures.
    _no_switch_acq = int(q(
        "select count(*) as n from (select experiment_id from single_cell_size_time "
        "group by experiment_id "
        "having count(try_cast(hours_since_switch as double)) = 0)"
    )["n"][0]) if "hours_since_switch" in _cols else 0
    _origins = {"The split start": "hours_since_split_start"}
    if _switch_rows:
        _origins = {"The last medium switch": "hours_since_switch", **_origins}
    length_origin_select = mo.ui.dropdown(
        options=_origins, value=next(iter(_origins)), label="Hours from",
    )
    if not _switch_rows:
        length_origin_note = (
            "_Hours count from the split start only: no member declares a medium "
            "timeline (`movies.timelapse_labels`), so there is no switch to count "
            "from. A split whose analysis starts after its medium arrived is then "
            "not aligned by time in that medium._"
        )
    else:
        length_origin_note = (
            "_Counting from the last medium switch aligns acquisitions by time in "
            "the split's medium; the split start does not where an analysis window "
            "begins after the switch. "
            + (f"{_no_switch_acq} acquisition(s) declare no medium timeline and "
               "are left out when counting from the switch._"
               if _no_switch_acq else "Every acquisition declares a timeline._")
        )
    length_bin_select = mo.ui.dropdown(
        options={"0.25 h": 0.25, "0.5 h": 0.5, "1 h": 1.0, "2 h": 2.0},
        value="0.5 h", label="Time bin",
    )
    length_metric_select = mo.ui.dropdown(
        options={
            "Median cell length (µm)": "median_length_um",
            "95th-percentile cell length (µm)": "p95_length_um",
            "Long-cell fraction of cells": "long_cell_fraction",
            "Median cell area (µm²)": "median_area_um2",
            "95th-percentile cell area (µm²)": "p95_area_um2",
            "Median cell width (µm)": "median_width_um",
        },
        value="Median cell length (µm)", label="Measure",
    )
    return (
        length_bin_select, length_metric_select, length_origin_note,
        length_origin_select,
    )


@app.cell(hide_code=True)
def _(
    cell_group_sql, group_expr, growth_columns, has, leave_declared, leave_sparse,
    length_bin_select, length_metric_select, length_origin_select,
    named_channel_sql, pl, position_gate_sql, q, replicate_expr, whole_sql,
):
    #: One row per acquisition x channel x split x level x POSITION x time bin:
    #: the frames inside a bin are averaged per position here, in the query, so
    #: the frame is small enough to gate and select. The gate is the RUNNER'S
    #: verdict, read from the table's own flags (`sparse_excluded`,
    #: `coupled_excluded`, `declared_excluded`, judged by `single_cell_analysis`
    #: against each experiment's own threshold) — a reader shows the runner's
    #: verdict and never re-derives it. Only the whole chamber's count and the
    #: declared reason are joined from `growth_data`, to name what left.
    _w = float(length_bin_select.value)
    _v = f"try_cast(t.{length_metric_select.value} as double)"
    _channel, _channel_join = named_channel_sql("t")
    _, _gate_join = position_gate_sql("t", _channel)
    _group, _group_join = cell_group_sql("t", _channel)
    _count = (
        "max(gp.cells_per_frame_median)"
        if _gate_join and "cells_per_frame_median" in growth_columns
        else "cast(null as double)"
    )
    _reason = (
        "max(gp.declared_exclusion_reason)"
        if _gate_join and "declared_exclusion_reason" in growth_columns
        else "cast(null as varchar)"
    )

    def _flag(col):
        return f"coalesce(bool_or(try_cast(t.{col} as boolean)), false)"

    def _rows(clock):
        _h = f"try_cast(t.{clock} as double)"
        return q(
            "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
            + group_expr("e") + " as experiment_group, "
            "e.experiment_id, e.date, e.microscope, "
            "coalesce(nullif(e.group_by_factor, ''), '(unbound)') as axis_factor, "
            f"{_channel} as channel, {_group} as cell_group, t.split, t.position, "
            "try_cast(t.level as varchar) as level, "
            f"floor({_h} / {_w}) * {_w} + {_w / 2} as hours, "
            f"avg({_v}) as value, "
            f"{_flag('sparse_excluded')} as below_min_cells, "
            f"{_flag('coupled_excluded')} as partner_below_min_cells, "
            f"{_flag('declared_excluded')} as declared_excluded, "
            f"{_reason} as declared_exclusion_reason, "
            f"{_count} as cells_per_frame_median "
            "from single_cell_size_time t join experiments e using (experiment_id) "
            f"{_channel_join} {_gate_join} {_group_join} "
            f"where {whole_sql('t', 'single_cell_size_time')} "
            f"and e.dq_trustworthy is not false and {_v} is not null "
            "group by all"
        ) if has("single_cell_size_time", "experiments") else None

    def _gated(df):
        _c = set(df.columns) if df is not None else set()
        df, _decl = leave_declared(df, _c)
        df, _out, _basis = leave_sparse(df, _c)
        return df, (_out, _decl, _basis)

    length_rows, length_left_out = _gated(_rows(length_origin_select.value))
    #: The split-start twin, for a split with no medium switch before it (the
    #: first split): counting it from "the switch" would leave it empty, so the
    #: chart falls back to its own start for that split alone and says so.
    #: One clock per chart, never mixed across acquisitions.
    length_rows_start, length_left_out_start = (
        _gated(_rows("hours_since_split_start"))
        if length_origin_select.value != "hours_since_split_start"
        else (length_rows, length_left_out)
    )

    # A chamber the clock cannot place has no hours: no medium switch is recorded
    # before its split, or nothing times its frames. It is kept apart AFTER the
    # gates (a gated chamber is named by the gate) and named under the chart,
    # never dropped unsaid.
    def _timed(df):
        if df is None or df.is_empty():
            return df, None
        return (df.filter(pl.col("hours").is_not_null()),
                df.filter(pl.col("hours").is_null()))

    length_rows, length_no_hours = _timed(length_rows)
    length_rows_start, length_no_hours_start = _timed(length_rows_start)
    return (
        length_left_out, length_left_out_start, length_no_hours,
        length_no_hours_start, length_rows, length_rows_start,
    )


@app.cell(hide_code=True)
def _(length_no_hours, length_rows, mo):
    #: The levels drawn — all by default, as the Depth profile's selector. A
    #: level only chambers with no hours carry is offered too, so the panel can
    #: name them.
    _levels = sorted({
        str(v)
        for _f in (length_rows, length_no_hours)
        if _f is not None and not _f.is_empty()
        for v in _f["level"].to_list() if v is not None
    })
    length_level_select = mo.ui.multiselect(
        options=_levels, value=_levels, label="Levels",
    )
    return (length_level_select,)


@app.cell(hide_code=True)
def _(
    T975, alt, chambers_by_acquisition, fade, group_key, has, left_out_note,
    legend_toggle, length_bin_select, length_left_out, length_left_out_start,
    length_level_select, length_metric_select, length_no_hours,
    length_no_hours_start, length_origin_note, length_origin_select,
    length_rows, length_rows_start, mo, organism_color,
    params_disagreement_note, pl, replicates_toggle, sel,
    selection_note, figure, length_font, split_name, unoffered_note,
):
    _metric = {v: k for k, v in length_metric_select.options.items()}.get(
        length_metric_select.value, "Cell size")
    _origin = {v: k for k, v in length_origin_select.options.items()}.get(
        length_origin_select.value, "the split start").lower()
    _lt = sel(length_rows)
    _lt_out, _lt_decl, _lt_basis = length_left_out
    #: The first split has no medium switch before it, so on the switch clock
    #: it has no rows at all. Fall back to ITS start for that split alone (one
    #: clock per chart; acquisitions are never mixed across clocks) and say so.
    _clock_note = ""
    _from_switch = length_origin_select.value != "hours_since_split_start"
    _no_hours = sel(length_no_hours)
    if (length_origin_select.value != "hours_since_split_start"
            and (_lt is None or _lt.is_empty())):
        _alt_rows = sel(length_rows_start)
        if _alt_rows is not None and not _alt_rows.is_empty():
            _lt = _alt_rows
            _lt_out, _lt_decl, _lt_basis = length_left_out_start
            _origin = "the split start"
            _from_switch, _no_hours = False, sel(length_no_hours_start)
            _clock_note = (
                "_No medium switch precedes this split (it is the first one), "
                "so its hours count from the split start._"
            )
    # Named before any branch, so a level whose every chamber has no hours still
    # says why it is empty.
    _no_hours_note = ""
    if _no_hours is not None and not _no_hours.is_empty():
        _no_hours = _no_hours.filter(
            pl.col("level").is_in(list(length_level_select.value)))
    if _no_hours is not None and not _no_hours.is_empty():
        _n, _names = chambers_by_acquisition(_no_hours)
        _untimed_why = (
            "nothing times their frames: no recorded frame times "
            "(`Tiff/_frame_times.json`), and a frame interval "
            "(`growth_analysis.time_between_images_min`) that is no number of "
            "minutes"
        )
        _no_hours_note = (
            f"_**Left off this clock, with no hours:** {_n} chamber(s): {_names}. "
            + ("Either no medium switch is recorded at or before this split's "
               "start (`movies.timelapse_labels`), or " if _from_switch
               else "For these, ")
            + _untimed_why
            + (". Counting from the split start draws those whose frames are "
               "timed._" if _from_switch else "._")
        )
    if not has("single_cell_size_time"):
        length_chart = mo.callout(mo.md(
            "**No `single_cell_size_time` table.** This database was built by an "
            "older FriendChip, without the cell-size time course, or its "
            "members' `single_cell_analysis` predates it. Re-run "
            "`single_cell_analysis` on the members, then rebuild the database "
            "(`growth-database --study <dir>`)."
        ), kind="warn")
    elif _lt is None or _lt.is_empty():
        length_chart = mo.md("*Nothing matches the current selection.*")
    else:
        _d = _lt.filter(
            _lt["value"].is_not_null()
            & _lt["level"].is_in(list(length_level_select.value))
        )
        if _d.is_empty():
            length_chart = mo.md("_Nothing for that combination._")
        else:
            # A level is a level OF a factor: two configurations that vary
            # different things but spell a level alike are never one trace.
            _mixed = _d["axis_factor"].n_unique() > 1
            _d = _d.with_columns(
                (pl.col("axis_factor") + ": " + pl.col("level")).alias("level_key")
                if _mixed else pl.col("level").alias("level_key")
            )
            _k = group_key(_d)
            _trace = ["organism", "level_key"] + (
                [_k] if _k and _k != "replicate" else [])
            # Positions are technical replicates: one value per ACQUISITION
            # first (the mean of its positions' per-bin values), then the mean
            # and 95% CI across acquisitions, so a date with more chambers does
            # not weigh more.
            _by_rep = _d.group_by(list(dict.fromkeys(
                _trace + ["hours", "replicate", "strain_condition"]
            ))).agg(pl.col("value").mean().alias("value"))
            _agg = (
                _by_rep.group_by(
                    _trace + ["hours"] + (["replicate"] if _k == "replicate" else []))
                .agg(
                    pl.col("value").mean().alias("mean"),
                    pl.col("value").std().alias("sd"),
                    pl.len().alias("n_acquisitions"),
                )
                .with_columns(
                    pl.col("n_acquisitions").map_elements(
                        lambda n: T975.get(int(n) - 1, 1.96) if n > 1 else None,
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
                .drop("_t")
                .sort(_trace + ["hours"])
            )
            _n_acq = _by_rep["replicate"].n_unique()
            _sel = legend_toggle("organism")
            _colour = organism_color(_d)
            # Short: every panel repeats it. The bin width is in the chart title.
            _x = alt.X("hours:Q", title=f"h since {_origin.removeprefix('the ')}")
            _y = alt.Y("y:Q", title=_metric)
            # One panel per level, the organisms coloured by identity inside it:
            # eight dashed traces in one panel could not be told apart. A facet
            # needs ONE dataset, so both layers live in one long frame and each
            # layer filters its own rows; a facet also cannot take a container
            # width, so each panel gets a fixed one.
            _det = [_k] if _k else []
            _all = pl.concat([
                *([_by_rep.rename({"value": "y"}).with_columns(pl.lit("acq").alias("layer"))]
                  if replicates_toggle.value else []),
                _agg.rename({"mean": "y"}).with_columns(pl.lit("mean").alias("layer")),
            ], how="diagonal_relaxed")
            # Only what the layers encode or show travels to the browser.
            _all = _all.select([c for c in dict.fromkeys((
                "layer", "hours", "y", "lo", "hi", "ci95", "n_acquisitions", "organism",
                "strain_condition", "replicate", "level_key", *_det,
            )) if c in _all.columns])

            def _lvl_sort(v):
                try:
                    return (0, float(str(v).split(": ")[-1]))
                except ValueError:
                    return (1, str(v))
            _levels = sorted(_all["level_key"].unique().to_list(), key=_lvl_sort)
            _layers = []
            if replicates_toggle.value:
                _layers.append(
                    alt.Chart().transform_filter(alt.datum.layer == "acq")
                    .mark_line(strokeWidth=1)
                    .encode(
                        x=_x, y=_y, color=_colour,
                        detail=alt.Detail(["replicate:N", "strain_condition:N"]),
                        opacity=fade(_sel, 0.3),
                        tooltip=["organism", "strain_condition", "replicate",
                                 "level_key", "hours", alt.Tooltip("y:Q", title="value")],
                    )
                )
            _layers.append(
                alt.Chart().transform_filter(alt.datum.layer == "mean")
                .mark_errorbar().encode(
                    x=_x, y=alt.Y("lo:Q", title=_metric), y2="hi:Q", color=_colour,
                    opacity=fade(_sel),
                    detail=alt.Detail([f"{c}:N" for c in _det] or ["organism:N"]),
                )
            )
            _layers.append(
                alt.Chart().transform_filter(alt.datum.layer == "mean")
                .mark_line(point=alt.OverlayMarkDef(size=24), strokeWidth=2.2)
                .encode(
                    x=_x, y=_y, color=_colour,
                    detail=alt.Detail([f"{c}:N" for c in _det] or ["organism:N"]),
                    opacity=fade(_sel),
                    tooltip=[c for c in ("organism", "level_key", _k or "organism",
                                         "hours", "ci95", "n_acquisitions")
                             if c in _all.columns] + [alt.Tooltip("y:Q", title="mean")],
                )
                .add_params(_sel)
            )
            _w_panel = max(220, int(900 / max(1, len(_levels))))
            length_chart = figure(
                alt.layer(*_layers, data=_all)
                .properties(width=_w_panel, height=340)
                .facet(column=alt.Column("level_key:N", sort=_levels,
                                         title="Level"))
                .resolve_scale(y="shared")
                .properties(title=alt.TitleParams(
                    f"{_metric} over time — the mean of {_n_acq} acquisition(s) "
                    "(± 95% CI across acquisitions)",
                    subtitle=f"Hours since {_origin}, {length_bin_select.value:g} h bins; "
                             "one panel per level",
                )),
                f"{length_metric_select.value}_over_time_{split_name()}", length_font,
            )
    length_panel = mo.vstack([
        mo.md("""
        Cell length, area and width frame by frame, from `single_cell_analysis`.
        The bold line is the mean across acquisitions with a 95% CI. The faint
        lines are the acquisitions, each averaged over its positions.

        Every cell-frame counts here, so a level's length need not match the
        per-split summary. A long mask can be two merged cells.
        """),
        mo.hstack([length_metric_select, length_origin_select, length_bin_select],
                  justify="start"),
        mo.md(length_origin_note),
        mo.md(_clock_note),
        mo.md(_no_hours_note),
        length_level_select,
        length_chart,
        mo.md(selection_note(_lt)),
        mo.md(unoffered_note(length_rows)),
        left_out_note(sel(_lt_out), sel(_lt_decl), _lt_basis),
        params_disagreement_note(
            _lt, pooled=_lt is not None and not _lt.is_empty()
            and group_key(_lt) != "replicate",
        ),
        mo.md(
            "_Acquisitions whose data-quality verdict is untrustworthy are left "
            "out; the chambers `single_cell_analysis` flagged (sparse, coupled to a "
            "sparse partner, or declared excluded) leave every mean above._"
        ),
    ])
    return (length_panel,)


# ─── Growth spread: the whole chamber beside each interface ───────
@app.cell(hide_code=True)
def _(has, mo, q):
    def _both_um(scope):
        """The distance of an `interface_both_<R>um` scope as text (``12.5``), or
        None: of the scopes this tab reads (`_judged`), the one that is not the
        whole chamber (a copy of `io.scopes.parse_scope` for it)."""
        import re

        hit = re.fullmatch(r"interface_both_([0-9]+(?:p[0-9]+)?)um", str(scope))  # scope-door-exempt: template copy
        return hit[1].replace("p", ".") if hit else None

    def cells_label(scope):
        """A selection of cells as the page names it: ``whole chamber``,
        ``interface 5 µm``. Any other scope keeps its own token: the default
        interface scope is no one selection of cells."""
        if scope == "whole_chamber":  # scope-door-exempt: template copy
            return "whole chamber"
        _um = _both_um(scope)
        return f"interface {_um} µm" if _um else str(scope)

    def _farthest_first(scope):
        _um = _both_um(scope)
        return (0, 0.0, str(scope)) if _um is None else (1, -float(_um), "")

    #: The selections the members' stage recorded, in the order it draws them:
    #: the whole chamber, then the interfaces from the farthest in.
    _scopes = sorted(
        q("select distinct scope from growth_distribution_chambers "
          "where scope is not null")["scope"].to_list(),
        key=_farthest_first,
    ) if has("growth_distribution_chambers") else []
    spread_cells_select = mo.ui.multiselect(
        options={cells_label(s): s for s in _scopes},
        value=[cells_label(s) for s in _scopes], label="Cells",
    )
    spread_matched_toggle = mo.ui.checkbox(
        value=True, label="Only chambers drawn in every choice",
    )
    return cells_label, spread_cells_select, spread_matched_toggle


@app.cell(hide_code=True)
def _(
    cell_group_sql, group_expr, growth_columns, has, has_dose_factor,
    has_dose_splits, leave_declared, leave_sparse, pl, q, replicate_expr, split_sql,
):
    #: The stage's own two tables, narrowed to the chosen split: one row per
    #: chamber x cell type x selection of cells (its median and whether the stage
    #: drew it), and the counts its violin is drawn from. Nothing here is
    #: recomputed from a growth rate.
    _who = (
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, "
        "e.experiment_id, e.date, e.microscope, "
    )
    spread_rows = q(
        _who + "coalesce(nullif(e.group_by_factor, ''), '(unbound)') as axis_factor, "
        "t.channel, t.cell_group, t.scope, "
        "try_cast(t.position as double) as position, "
        "try_cast(t.level as varchar) as level, "
        "try_cast(t.n_windows as bigint) as n_windows, "
        "try_cast(t.median as double) as chamber_median, "
        "coalesce(try_cast(t.drawn as boolean), false) as drawn "
        "from growth_distribution_chambers t join experiments e using (experiment_id) "
        f"where e.dq_trustworthy is not false and {split_sql('t.split')}"
    ) if has("growth_distribution_chambers", "experiments") else None
    spread_bins = q(
        "select t.experiment_id, t.channel, t.scope, "
        "try_cast(t.position as double) as position, "
        "try_cast(t.growth_rate as double) as growth_rate, "
        "try_cast(t.n_windows as double) as n_windows "
        f"from growth_distribution_bins t where {split_sql('t.split')}"
    ) if has("growth_distribution_bins") else None

    #: The gates, judged per SELECTION: the stage gates each interface by that
    #: scope's own growth table, so `growth_data`'s flags are read within each
    #: scope. The stage had already left the gated chambers out of
    #: its tables, which is why they are named from `growth_data`; a chamber
    #: declared excluded since then is still in them, and leaves here.
    _flags = (
        ("cells_per_frame_median", "min(try_cast(g.cells_per_frame_median as double))"),
        ("below_min_cells", "bool_or(g.below_min_cells)"),
        ("partner_below_min_cells", "bool_or(g.partner_below_min_cells)"),
        ("declared_excluded", "bool_or(g.declared_excluded)"),
        ("declared_exclusion_reason", "max(g.declared_exclusion_reason)"),
    )
    _group, _group_join = cell_group_sql("g")
    _judged = q(
        _who + f"g.channel, {_group} as cell_group, g.scope, "
        "try_cast(g.position as double) as position, "
        "try_cast(any_value(g.level) as varchar) as level"
        + "".join(f", {e} as {n}" for n, e in _flags if n in growth_columns)
        # A blank rate is a chamber no window of which is in that selection.
        + (", count(try_cast(g.growth_rate_all_windows as double)) > 0"
           if "growth_rate_all_windows" in growth_columns else ", true")
        + " as has_rate from growth_data g join experiments e using (experiment_id) "
        f"{_group_join} where e.dq_trustworthy is not false and {split_sql('g.split_label')} "
        "and (g.scope = 'whole_chamber' "  # scope-door-exempt: template copy
        "or g.scope like 'interface\\_both\\_%' escape '\\') "  # scope-door-exempt: template copy
        "group by all order by g.scope desc"
    ) if has("growth_data", "experiments") and {
        "scope", "split_label", "position", "channel", "level"
    } <= growth_columns else None
    _judged, _decl = leave_declared(_judged, growth_columns)
    spread_expected, _out, _basis = leave_sparse(_judged, growth_columns)
    spread_left_out = (_out, _decl, _basis)
    _chamber = ["experiment_id", "channel", "scope", "position"]
    for _gone in (_out, _decl):
        if (spread_rows is not None and not spread_rows.is_empty()
                and _gone is not None and not _gone.is_empty()):
            spread_rows = spread_rows.join(
                _gone.select(_chamber).unique(), on=_chamber, how="anti")
    #: The acquisitions whose chosen split has no dose and comes before the last
    #: one that has, with the dose's factor: a level there is the dose a chamber
    #: gets LATER, and the stage's axis says so (`_violin_xlabels`).
    spread_before_dose = q(
        "with starts as (select experiment_id, split, "
        "min(try_cast(frame as double)) as first from growth_time group by all), "
        "doses as (select experiment_id, dose_factor, case when "
        "json_valid(dose_splits) then from_json(dose_splits, '[\"VARCHAR\"]') end "
        "as splits from experiments) "
        "select d.experiment_id, any_value(d.dose_factor) as dose_factor "
        "from doses d join starts h using (experiment_id) "
        "join starts l using (experiment_id) "
        f"where {split_sql('h.split')} and list_contains(d.splits, l.split) "
        "and not coalesce(list_contains(d.splits, h.split), false) "
        "and h.first < l.first group by all"
    ) if has_dose_factor and has_dose_splits and has(
        "growth_time", "experiments") else pl.DataFrame()
    return (
        spread_before_dose, spread_bins, spread_expected, spread_left_out, spread_rows,
    )


@app.cell(hide_code=True)
def _(alt, np, pl):
    # figure-door: built here, shown through `figure` by the Growth spread panel.
    def spread_outline(chambers, width):
        """``(at, density)`` of one violin, each chamber counted once: a copy of the
        runner's `chamber_violin` (its smoothing, 1.5 bins, and the middle 99% it
        draws), held to it by a parity test. ``chambers`` is a list of
        ``(bin numbers, counts)``."""
        pad = 7
        low = min(int(min(i)) for i, _n in chambers) - pad
        high = max(int(max(i)) for i, _n in chambers) + 1 + pad
        mean = np.zeros(high - low)
        for index, counts in chambers:
            counts = np.asarray(counts, dtype=float)
            mean[np.asarray(index, dtype=int) - low] += counts / counts.sum() / width
        # The runner smooths with `scipy.ndimage.gaussian_filter1d`, cut at 4
        # widths (6 bins); the padding keeps every count that far from an end.
        kernel = np.exp(-0.5 * (np.arange(-6, 7) / 1.5) ** 2)
        density = np.convolve(
            mean / len(chambers), kernel / kernel.sum(), mode="same")
        share = np.cumsum(density) / density.sum()
        ends = slice(
            int(np.searchsorted(share, 0.005)), int(np.searchsorted(share, 0.995)) + 1)
        return (np.arange(low, high) * width)[ends], density[ends]

    def spread_frames(chambers, bins, cells, levels, width=0.01):
        """``(outlines, chamber medians, acquisition medians)`` of one panel.

        ``chambers`` are the chambers drawn and ``bins`` their counts, both keyed by
        ``chamber`` and ``cells``; ``cells`` names the selections in drawing order
        and ``levels`` orders the levels. Positions along x are in levels, the first
        at 0. An acquisition's median is the median of its chambers' medians, each
        of which is the stage's.
        """
        step = 0.9 / max(len(cells), 1)
        half = 0.3 if len(cells) == 1 else 0.47 * step
        where = pl.DataFrame([
            {"level_key": level, "cells": name,
             "x": round(n + (m - (len(cells) - 1) / 2) * step, 3)}
            for n, level in enumerate(levels) for m, name in enumerate(cells)
        ])
        chambers = chambers.join(where, on=["level_key", "cells"], how="inner")
        outlines = []
        for (x, name), held in sorted(
            chambers.partition_by(["x", "cells"], as_dict=True).items()
        ):
            mine = bins.filter(pl.col("cells") == name).join(
                held.select("chamber"), on="chamber", how="semi")
            if mine.is_empty():
                continue
            at, density = spread_outline([
                ((one["growth_rate"] / width).round().cast(pl.Int64).to_numpy(),
                 one["n_windows"].to_numpy())
                for one in mine.partition_by("chamber")
            ], width)
            wide = density / density.max() * half
            # Every second bin and the last: the curve is smoothed over more than
            # that, and half the rows keep eight panels light for the browser.
            kept = np.unique(np.append(np.arange(0, len(at), 2), len(at) - 1))
            at, wide = at[kept], wide[kept]
            outlines.append(pl.DataFrame({
                "violin": f"{x:g}", "cells": name, "growth_rate": at.round(4),
                "left": (x - wide).round(3), "right": (x + wide).round(3),
            }))
        per_acquisition = chambers.group_by(
            ["replicate", "strain_condition", "level_key", "cells", "x"]
        ).agg(
            pl.col("chamber_median").median().round(5).alias("median"),
            pl.len().alias("n_chambers"),
        ).sort(["replicate", "x"])
        return (
            pl.concat(outlines) if outlines else pl.DataFrame(),
            chambers.select(
                "chamber", "replicate", "position", "level_key", "cells", "x",
                pl.col("chamber_median").round(5).alias("median"), "n_windows"),
            per_acquisition,
        )

    def spread_chart(frames, cells, levels, colour, *, title, subtitle, x_title,
                     y_domain, name, acquisitions=True, chambers=False):
        """One panel: the whole chamber grey, the interfaces in the cell type's
        colour, palest farthest, as the stage draws them."""
        import json

        outlines, per_chamber, per_acquisition = frames
        near = [c for c in cells if c != "whole chamber"]
        rgb = [int(colour.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]

        def _tint(rank):
            strength = 1.0 if len(near) == 1 else 0.35 + 0.65 * rank / (len(near) - 1)
            return "#" + "".join(
                f"{round(255 - (255 - c) * strength):02x}" for c in rgb)

        fills = ["#8a8a8a" if c == "whole chamber" else _tint(near.index(c))
                 for c in cells]
        y = alt.Y("growth_rate:Q", title="Growth rate (h⁻¹)",
                  scale=alt.Scale(domain=y_domain, nice=False))
        layers = [alt.Chart(outlines).mark_area(
            orient="horizontal", stroke="black", strokeWidth=0.8, opacity=1,
        ).encode(
            x=alt.X(
                "left:Q", title=x_title,
                scale=alt.Scale(domain=[-0.55, len(levels) - 0.45], nice=False),
                axis=alt.Axis(
                    values=list(range(len(levels))), grid=False, labelLimit=400,
                    labelExpr=f"split({json.dumps(levels)}[datum.value], ' + ')"),
            ),
            x2="right:Q", y=y, detail="violin:N",
            color=alt.Color(
                "cells:N", scale=alt.Scale(domain=list(cells), range=fills),
                legend=alt.Legend(title="Cells")),
        )]
        if chambers:
            layers += [
                alt.Chart(per_chamber).mark_line(
                    color="#222222", strokeWidth=0.4, opacity=0.35,
                ).encode(x="x:Q", y="median:Q", order="x:Q",
                         detail=["chamber:N", "level_key:N"]),
                alt.Chart(per_chamber).mark_point(
                    filled=True, color="#222222", size=10, opacity=0.5,
                ).encode(x="x:Q", y="median:Q", tooltip=[
                    "replicate:N", "position:N", "level_key:N", "cells:N",
                    alt.Tooltip("median:Q", format=".3f"), "n_windows:Q"]),
            ]
        if acquisitions:
            layers += [
                alt.Chart(per_acquisition).mark_line(
                    color="#222222", strokeWidth=1,
                ).encode(x="x:Q", y="median:Q", order="x:Q",
                         detail=["replicate:N", "strain_condition:N", "level_key:N"]),
                alt.Chart(per_acquisition).mark_point(
                    filled=True, fill="white", stroke="#222222", strokeWidth=1,
                    size=40, opacity=1,
                ).encode(x="x:Q", y="median:Q", tooltip=[
                    "replicate:N", "strain_condition:N", "level_key:N", "cells:N",
                    alt.Tooltip("median:Q", format=".3f"), "n_chambers:Q"]),
            ]
        # Zoomed like every chart, under a name of its own: side by side, unnamed
        # ones are one selection.
        return alt.layer(*layers).properties(
            width=max(420, 44 * len(cells) * len(levels)), height=300,
            title=alt.TitleParams(title, subtitle=subtitle),
        ).interactive(name=name)

    return spread_chart, spread_frames


@app.cell(hide_code=True)
def _(
    alt, cells_label, chambers_by_acquisition, factor_axis_label, figure, group_key,
    has, left_out_note, mo, organism_color, params_disagreement_note, pl,
    points_toggle, replicates_toggle, sel, selection_note, split_name,
    spread_before_dose, spread_bins, spread_cells_select, spread_chart, spread_expected, spread_font,
    spread_frames, spread_left_out, spread_matched_toggle, spread_rows,
):
    #: More panels than this are not drawn at once, to keep the page light; the
    #: ones left are named. Measured on 39 acquisitions with every chamber dot on:
    #: 3.3 to 7.4 MB. marimo caps a cell's own output, not a tab it loads when
    #: opened, so no size here blanks the page.
    _MAX_PANELS = 8
    _chamber = ["experiment_id", "channel", "position"]
    _cells = [s for s in spread_cells_select.options.values()
              if s in set(spread_cells_select.value)]
    _order = [cells_label(s) for s in _cells]

    def _picked(df):
        df = sel(df)
        if df is None or df.is_empty() or "scope" not in df.columns:
            return df
        return df.filter(pl.col("scope").is_in(_cells))

    def _level_order(v):
        try:
            return (0, float(str(v).split(": ")[-1]), "")
        except ValueError:
            return (1, 0.0, str(v))

    def _named(df):
        # By cell type: the gates and the stage judge each one in a chamber apart.
        _parts = []
        for (_role,), _rows in sorted(df.partition_by(["role"], as_dict=True).items()):
            _n, _names = chambers_by_acquisition(_rows)
            _parts.append(f"{_role}, {_n} chamber(s): {_names}")
        return " · ".join(_parts)

    _d = _picked(spread_rows)
    _expected = _picked(spread_expected)
    _out, _decl, _basis = spread_left_out
    _any = _d is not None and not _d.is_empty()
    _notes = []
    if _expected is not None and not _expected.is_empty():
        # Kept by the gates, and yet with no row in the stage's table.
        _none = _expected if not _any else _expected.join(
            _d.select("experiment_id").unique(), on="experiment_id", how="anti")
        if not _none.is_empty():
            _notes.append(
                "**No distributions recorded for this split** (re-run "
                "`growth_significance` there, then rebuild the database): "
                + ", ".join(sorted({
                    f"{r['strain_condition']} {r['replicate']}"
                    for r in _none.iter_rows(named=True)})))
        for _s in _cells if _any else []:
            _gap = _expected.filter(pl.col("scope") == _s).join(
                _d.select("experiment_id").unique(), on="experiment_id", how="semi"
            ).join(_d.filter(pl.col("scope") == _s).select(_chamber).unique(),
                   on=_chamber, how="anti")
            for _rated, _what in (
                (False, "no window of growth in it:**"),
                (True, "a growth rate but no distribution** (re-run "
                       "`growth_significance` there, then rebuild the database):"),
            ):
                _these = _gap.filter(pl.col("has_rate") == _rated)
                if not _these.is_empty():
                    _notes.append(
                        f"**{cells_label(_s)}, {_what} {_named(_these)}")
    if _any:
        for _s in _cells:
            _few = _d.filter((pl.col("scope") == _s) & ~pl.col("drawn"))
            if not _few.is_empty():
                _notes.append(
                    f"**{cells_label(_s)}, too few windows for a violin** "
                    f"(`growth_significance`'s own verdict): {_named(_few)}")
        _d = _d.filter(pl.col("drawn"))
        if spread_matched_toggle.value and not _d.is_empty():
            _held = _d.group_by(_chamber).agg(pl.col("scope").n_unique().alias("_n"))
            _whole = _held.filter(pl.col("_n") == len(_cells)).select(_chamber)
            _partial = _d.join(_whole, on=_chamber, how="anti")
            _d = _d.join(_whole, on=_chamber, how="semi")
            if not _partial.is_empty():
                _notes.append(
                    "**Not drawn in every choice of cells,** so left out of all of "
                    f"them: {_named(_partial)}")

    if not has("growth_distribution_chambers", "growth_distribution_bins"):
        spread_figure = mo.callout(mo.md(
            "**No growth-distribution tables** (`growth_distribution_chambers`, "
            "`growth_distribution_bins`). This database was built by an older "
            "FriendChip, or its members' `growth_significance` predates "
            "the growth violins. Re-run `growth_significance` on the members, then "
            "rebuild the database (`growth-database --study <dir>`)."
        ), kind="warn")
    elif not _cells:
        spread_figure = mo.md("*Choose at least one selection of cells.*")
    elif not _any:
        spread_figure = mo.md("*Nothing matches the current selection.*")
    elif _d.is_empty():
        spread_figure = mo.md(
            "_No chamber is drawn in every choice of cells: choose fewer, or untick "
            "*Only chambers drawn in every choice*._"
        )
    else:
        # A level is a level OF a factor: two configurations that vary different
        # things but spell a level alike never share a violin.
        _mixed = _d["axis_factor"].n_unique() > 1
        _level = pl.col("level").fill_null("all")
        _id = pl.concat_str([pl.col(c).cast(pl.String) for c in _chamber], separator="/")
        _names_of = {s: cells_label(s) for s in _cells}
        _d = _d.with_columns(
            (pl.col("axis_factor") + ": " + _level if _mixed else _level)
            .alias("level_key"),
            _id.alias("chamber"),
            pl.col("scope").replace_strict(_names_of).alias("cells"),
        )
        _bins = spread_bins.filter(pl.col("scope").is_in(_cells)).with_columns(
            _id.alias("chamber"),
            pl.col("scope").replace_strict(_names_of).alias("cells"),
        ).join(_d.select("chamber", "cells"), on=["chamber", "cells"], how="semi")
        _k = group_key(_d)
        # One acquisition is one experiment: two configurations imaged on one
        # day and microscope are not one.
        _trace = ["organism", "role"] + (
            ["replicate", "strain_condition"] if _k == "replicate"
            else [_k] if _k else [])
        _hue = organism_color(_d).to_dict()["scale"]
        _hue = dict(zip(_hue["domain"], _hue["range"], strict=True))
        _levels = sorted(_d["level_key"].unique().to_list(), key=_level_order)
        _panels = sorted(
            _d.partition_by(_trace, as_dict=True).items(),
            key=lambda kv: tuple(str(v) for v in kv[0]))
        if len(_panels) > _MAX_PANELS:
            _notes.insert(0, (
                f"**{len(_panels) - _MAX_PANELS} of {len(_panels)} panels not drawn** "
                "(choose fewer in the sidebar): " + "; ".join(
                    " · ".join(str(v) for v in key)
                    for key, _ in _panels[_MAX_PANELS:])))
        _built = []
        for _key, _rows in _panels[:_MAX_PANELS]:
            # Several factors share no axis, so each panel keeps its own levels.
            _own = [v for v in _levels if not _mixed
                    or v in set(_rows["level_key"].to_list())]
            _frames = spread_frames(_rows, _bins, _order, _own)
            if not _frames[0].is_empty():
                _built.append((_key, _rows, _own, _frames))
        _low = min((float(f[0]["growth_rate"].min()) for *_, f in _built), default=0.0)
        _high = max((float(f[0]["growth_rate"].max()) for *_, f in _built), default=1.0)
        _room = 0.04 * ((_high - _low) or 1.0)
        _factors = sorted({str(v) for v in _d["axis_factor"].to_list()})
        _x_title = (
            "Level" if _mixed or _factors == ["(unbound)"]
            else factor_axis_label(_factors[0]))
        _later = {
            r["experiment_id"] for r in spread_before_dose.iter_rows(named=True)
            if str(r["dose_factor"] or "").strip()
            and factor_axis_label(r["dose_factor"]) == _x_title}
        if set(_d["experiment_id"].to_list()) <= _later:
            _x_title = f"later {_x_title}"
        _charts = []
        for _key, _rows, _own, _frames in _built:
            _count = {
                c: _rows.filter(pl.col("cells") == c)["chamber"].n_unique()
                for c in _order}
            _n_acq = _rows.select("replicate", "strain_condition").unique().height
            _charts.append(spread_chart(
                _frames, _order, _own, _hue[_key[0]],
                title=f"{_key[0]} ({_key[1]})"
                      + "".join(f" · {v}" for v in _key[2:]),
                subtitle=(
                    (f"{next(iter(_count.values()))} chambers"
                     if len(set(_count.values())) == 1 else
                     "chambers: " + " · ".join(f"{n} {c}" for c, n in _count.items()))
                    + f" · {_n_acq} acquisition(s)"),
                x_title=_x_title,
                y_domain=[_low - _room, _high + _room],
                name=f"spread_zoom_{len(_charts)}",
                acquisitions=replicates_toggle.value, chambers=points_toggle.value,
            ))
        spread_figure = figure(
            alt.vconcat(*_charts).resolve_scale(color="independent").properties(
                title="Growth rate of every window, whole chamber beside the "
                      f"interface ({split_name()})"),
            f"growth_spread_{split_name()}", spread_font,
        ) if _charts else mo.md(
            "_No window counts for these chambers: rebuild the database with "
            "`friendchip growth-database`._")
    spread_panel = mo.vstack([
        mo.md("""
        The spread of growth over a chamber's cells, and over those beside a
        partner. **A violin counts each chamber once.** White dots are
        acquisitions, small dots chambers. A line joins one acquisition across
        the choices of cells.

        **An interface is a partner-rich part of the chamber, not a distance.**
        The sidebar's metric and interface radius do not apply.
        """),
        mo.hstack([spread_cells_select, spread_matched_toggle], justify="start"),
        spread_figure,
        mo.accordion({"Chambers and acquisitions not in the violins": mo.md(
            "\n".join(f"- {n}" for n in _notes))}) if _notes else mo.md(""),
        mo.md(selection_note(_d)),
        left_out_note(_picked(_out), _picked(_decl), _basis),
        params_disagreement_note(
            _d, pooled=_any and not _d.is_empty() and group_key(_d) != "replicate"),
        mo.md(
            "_Acquisitions whose data-quality verdict is untrustworthy are left out. "
            "Each choice of cells is gated by the flags of its own growth table, as "
            "the stage gates it._"
        ),
    ])
    return (spread_panel,)


# ─── Growth rate over time, splits stitched ────────────────────────
@app.cell(hide_code=True)
def _(pl):
    def late_starters(starts, rep_col):
        """``({(acquisition, split)}, note)``: the acquisitions whose first
        imaged split is NOT their configuration's first, and that split.

        Splits are sequential media; an acquisition restarted part-way through
        an experiment (or started late) begins in a later medium, which then
        began BEFORE its first frame, by a time no setting records. Its clock
        is right (the session's), but "time since the split's first measured
        frame" is not time in the medium for it. The order is each split's
        median start across the configuration's acquisitions.

        Args:
            starts: One row per acquisition x split: ``rep_col``, ``split``,
                ``start_h`` and, when present, ``strain_condition``.
            rep_col: The acquisition column's name.
        """
        if starts is None or starts.is_empty():
            return set(), ""
        _cfg = ["strain_condition"] if "strain_condition" in starts.columns else []
        late, said = set(), []
        for _key, grp in (starts.group_by(_cfg) if _cfg else [((), starts)]):
            order = (
                grp.group_by("split").agg(pl.col("start_h").median().alias("_m"))
                .sort("_m")["split"].to_list()
            )
            if len(order) < 2:
                continue
            firsts = grp.sort("start_h").group_by(rep_col, maintain_order=True).first()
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
def _(mo):
    #: The panel's own controls. The x axis is the acquisition's own clock or
    #: its frame number; stitching puts every split on that one axis, side by
    #: side, instead of the sidebar's split alone.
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
    # 1 h / 10 frames by default: a stitched axis spans the whole acquisition
    # (~2 days), and the chart's rows are inlined into the page.
    gtime_bin_select = mo.ui.dropdown(
        options=_opts, value="1 h" if _hours else "10 frames", label="Bin",
    )
    return (gtime_bin_select,)


@app.cell(hide_code=True)
def _(
    cell_group_sql, group_expr, growth_columns, gtime_axis_select,
    gtime_bin_select, gtime_stitch_toggle, has, leave_declared, leave_sparse, metric_select, pl,
    position_gate_sql, q, replicate_expr, whole_sql,
):
    #: One row per acquisition x channel x split x level x POSITION x bin: the
    #: frames inside a bin are averaged per position in the query (as Cell
    #: size). `growth_time` carries no gate flags of its own, so the chamber's
    #: whole-chamber verdict is joined from `growth_data` (as Depth) and goes
    #: through the same two doors as Growth. The metric follows the sidebar;
    #: `growth_time_analysis` writes three of its metrics, and the panel says
    #: so for the others rather than drawing nothing.
    gtime_metrics = (
        set(q("select distinct metric from growth_time where metric is not null")
            .get_column("metric").to_list())
        if has("growth_time") else set()
    )
    gtime_metric_ok = metric_select.value in gtime_metrics
    _w = float(gtime_bin_select.value)
    #: The clock. Hours since the split's first measured frame line the
    #: acquisitions up by time in that medium, but on a STITCHED axis every
    #: split would start at 0 on top of the others, so stitching keeps the
    #: acquisition's own clock (the panel says so).
    _clock = gtime_axis_select.value
    if _clock == "split_hours" and gtime_stitch_toggle.value:
        _clock = "hours"
    _hours = _clock != "frame"
    _x = f"try_cast(t.{_clock} as double)"
    # Hours bin on their centre; frames on the bin's first frame, so a 1-frame
    # bin is the frame number itself.
    _bin = f"floor({_x} / {_w}) * {_w}" + (f" + {_w / 2}" if _hours else "")
    _gate_sel, _gate_join = position_gate_sql("t")
    #: The (channel, cell type) the stage grouped by; a table built before the
    #: column takes it from `cell_identity`, as `growth_data`'s rows do.
    _group, _group_join = (
        ("t.cell_group", "") if gtime_metric_ok and "cell_group" in q(
            "select * from growth_time limit 0").columns else cell_group_sql("t")
    )
    _metric = str(metric_select.value).replace("'", "''")
    _rows = q(
        "with t as (select g.*, try_cast(g.hours as double) - min("
        "try_cast(g.hours as double)) over (partition by g.experiment_id, g.split) "
        "as split_hours from growth_time g "
        f"where {whole_sql('g', 'growth_time')} and g.metric = '{_metric}') "
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, "
        "e.experiment_id, e.date, e.microscope, "
        "coalesce(nullif(e.group_by_factor, ''), '(unbound)') as axis_factor, "
        f"t.channel, {_group} as cell_group, t.split, t.position, "
        "try_cast(t.level as varchar) as level, "
        "t.time_source, "
        f"{_bin} as x, "
        "avg(try_cast(t.mean_growth_rate as double)) as value, "
        f"{_gate_sel} "
        "from t join experiments e using (experiment_id) "
        f"{_gate_join} {_group_join} "
        "where e.dq_trustworthy is not false "
        + ("" if _hours else f"and {_x} is not null ")
        + "and try_cast(t.mean_growth_rate as double) is not null "
        "group by all"
    ) if gtime_metric_ok and has("growth_time", "experiments") else None
    # `growth_columns`, as Depth: the joined frame always carries the flag
    # columns (NULL-cast when `growth_data` lacks them), so only the growth
    # table's own columns can say the gate could not run.
    _rows, _decl = leave_declared(_rows, growth_columns)
    _rows, _out, _basis = leave_sparse(_rows, growth_columns)
    # A position with no recorded frame times whose experiment's configured
    # frame interval is no interval has no hours, as `growth_time_clock` writes
    # it. It cannot sit on an hours axis, so its rows are kept
    # apart AFTER the gates (a gated chamber is named by the gate) and named
    # under the chart, never dropped unsaid. The frame axis still
    # draws them.
    gtime_untimed = (
        _rows.filter(pl.col("x").is_null())
        if _hours and _rows is not None and not _rows.is_empty() else None
    )
    if gtime_untimed is not None:
        _rows = _rows.filter(pl.col("x").is_not_null())
    gtime_rows, gtime_left_out = _rows, (_out, _decl, _basis)
    #: Where each acquisition's splits begin on its own clock, for the
    #: late-start check in the panel (`late_starters`).
    gtime_split_starts = q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        "g.split, min(try_cast(g.hours as double)) as start_h "
        "from growth_time g join experiments e using (experiment_id) "
        f"where {whole_sql('g', 'growth_time')} and e.dq_trustworthy is not false "
        "group by all"
    ) if gtime_metric_ok and has("growth_time", "experiments") else None
    return (
        gtime_left_out, gtime_metric_ok, gtime_metrics, gtime_rows,
        gtime_split_starts, gtime_untimed,
    )


@app.cell(hide_code=True)
def _(gtime_rows, gtime_untimed, mo):
    #: The levels drawn — all by default, as the Cell size panel's selector. A
    #: level only untimed positions carry is offered too, so the panel can name
    #: them.
    _levels = sorted({
        str(v)
        for _f in (gtime_rows, gtime_untimed)
        if _f is not None and not _f.is_empty()
        for v in _f["level"].to_list() if v is not None
    })
    gtime_level_select = mo.ui.multiselect(
        options=_levels, value=_levels, label="Levels",
    )
    return (gtime_level_select,)


@app.cell(hide_code=True)
def _(
    T975, alt, chambers_by_acquisition, fade, figure, group_key,
    gtime_axis_select, gtime_bin_select, gtime_font, gtime_left_out,
    gtime_level_select, gtime_metric_ok, gtime_metrics, gtime_rows,
    gtime_split_starts, gtime_stitch_toggle,
    gtime_untimed, has, late_starters, left_out_note, legend_toggle,
    metric_select, mo, organism_color, params_disagreement_note, pl,
    replicates_toggle, sel, selection_note, split_name,
):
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
    _metric_label = {v: k for k, v in metric_select.options.items()}.get(
        metric_select.value, str(metric_select.value))
    # Stitched, every split is drawn, so the sidebar's split does not narrow the
    # rows; each split is still its own trace and its own mean (below).
    _gt = sel(gtime_rows, split=not _stitch)
    _gt_out, _gt_decl, _gt_basis = gtime_left_out
    # Rows with no hours, in this selection: named here, before any branch, so
    # a level whose every position is untimed still says why it is empty.
    _untimed = sel(gtime_untimed, split=not _stitch) if _hours else None
    if _untimed is not None and not _untimed.is_empty():
        _untimed = _untimed.filter(
            pl.col("level").is_in(list(gtime_level_select.value)))
    if _untimed is not None and not _untimed.is_empty():
        _notes.append(
            "_**Left off this axis, with no hours:** "
            + chambers_by_acquisition(_untimed)[1]
            + ". These positions have no recorded frame times "
            "(`Tiff/_frame_times.json`), and their experiment's configured frame "
            "interval (`growth_analysis.time_between_images_min`) is no number of "
            "minutes, so nothing places them in time. The Frame axis draws them._"
        )
    #: Rows the chart may inline. Every row is written into the page, escaped,
    #: at ~0.5 kB a row (the default stitched view of a six-acquisition study
    #: came to 1.9 MB; a 0.25 h bin to 7.3 MB): 5000 rows keeps the panel under
    #: ~3 MB, light for the browser.
    _ROW_BUDGET = 5000
    if not has("growth_time"):
        gtime_chart = mo.callout(mo.md(
            "**No `growth_time` table.** This database was built by an older "
            "FriendChip, without the growth-rate time course. Rebuild it "
            "(`growth-database --study <dir>`); the members' existing "
            "`growth_time_analysis` output is enough, nothing needs re-running."
        ), kind="warn")
    elif not gtime_metric_ok:
        gtime_chart = mo.md(
            f"_No time course for `{metric_select.value}`: `growth_time_analysis` "
            "writes "
            + (", ".join(f"`{m}`" for m in sorted(gtime_metrics)) or "none")
            + ". Pick one of those as the growth metric in the sidebar._"
        )
    elif _gt is None or _gt.is_empty():
        gtime_chart = mo.md("*Nothing matches the current selection.*")
    else:
        _d = _gt.filter(_gt["level"].is_in(list(gtime_level_select.value)))
        if _d.is_empty():
            gtime_chart = mo.md("_Nothing for that combination._")
        else:
            # A level is a level OF a factor: two configurations that vary
            # different things but spell a level alike are never one trace.
            _mixed = _d["axis_factor"].n_unique() > 1
            _d = _d.with_columns(
                (pl.col("axis_factor") + ": " + pl.col("level")).alias("level_key")
                if _mixed else pl.col("level").alias("level_key")
            )
            _k = group_key(_d)
            _trace = ["organism", "level_key"] + (
                [_k] if _k and _k != "replicate" else [])
            # SPLIT is a key at every step: a stitched axis puts the splits side
            # by side, it never averages across a medium switch. Positions are
            # technical replicates: one value per ACQUISITION first, then the
            # mean and 95% CI across acquisitions.
            _rep_keys = list(dict.fromkeys(
                _trace + ["split", "replicate", "strain_condition"]))
            _agg_keys = _trace + ["split"] + (["replicate"] if _k == "replicate" else [])
            _by_rep = _d.group_by(_rep_keys + ["x"]).agg(
                pl.col("value").mean().alias("value"))
            # An acquisition imaged from a LATER medium on (its first split is
            # not its configuration's first): that split began before imaging,
            # so counting from its first frame does not line it up by time in
            # the medium. Named on every clock; on the split clock it keeps its
            # faint trace and leaves the means.
            _late, _late_text = late_starters(
                sel(gtime_split_starts, split=False, channel=False), "replicate")
            if _late_text:
                _notes.append(_late_text)
            _mean_src = _by_rep
            if _clock == "split_hours" and _late:
                _mean_src = _by_rep.join(
                    pl.DataFrame(sorted(_late), schema=["replicate", "split"],
                                 orient="row"),
                    on=["replicate", "split"], how="anti",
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
                        lambda n: T975.get(int(n) - 1, 1.96) if n > 1 else None,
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
                .drop("_t")
            )

            # GAPS: a new line segment wherever two consecutive bins of one
            # trace are more than a bin apart — between splits, before a split's
            # first full growth window, at a frame the export skipped — so a
            # line never bridges time nobody measured; the axis keeps the gap.
            def _segments(df, keys):
                return df.sort(keys + ["x"]).with_columns(
                    (pl.col("x").diff().fill_null(0) > 1.5 * _w)
                    .cast(pl.Int32).cum_sum().over(keys).alias("segment")
                )

            # A bin resting on ONE acquisition is that acquisition, not a mean:
            # it keeps its faint trace and gets no bold line (the line breaks).
            # Not when traces ARE the acquisitions (compare by replicate).
            _n_acq = _by_rep["replicate"].n_unique()
            if _n_acq > 1 and _k != "replicate":
                _alone = _agg.filter(pl.col("n_acquisitions") < 2)
                _agg = _agg.filter(pl.col("n_acquisitions") >= 2)
                if _alone.height:
                    _notes.append(
                        f"_{_alone.height} bin(s) rest on one acquisition (a split "
                        "that starts earlier or ends later there): they show only "
                        "that acquisition's faint trace, not a mean._"
                    )
            _by_rep = _segments(_by_rep, _rep_keys)
            _agg = _segments(_agg, _agg_keys)
            # Where each split sits: its span over the drawn acquisitions, and
            # how far its START moves between them (a mean at one x then pools
            # acquisitions at different times in that medium — said below).
            _starts = _by_rep.group_by(["replicate", "split"]).agg(
                pl.col("x").min().alias("start"), pl.col("x").max().alias("end"))
            _spans = (
                _starts.group_by("split")
                .agg(
                    pl.col("start").min().alias("x"),
                    pl.col("end").max().alias("x2"),
                    (pl.col("start").max() - pl.col("start").min()).alias("spread"),
                    # The ORDER is the typical start, not the earliest: one
                    # acquisition whose first split carries a later split's name
                    # must not reorder the media for all of them.
                    pl.col("start").median().alias("_order"),
                )
                .sort("_order")
            )
            _order = _spans["split"].to_list()
            _moved = _spans.filter(pl.col("spread") > _w)
            if _stitch and len(_order) > 1:
                _overlap = any(
                    nxt < prev for prev, nxt in zip(
                        _spans["x2"].to_list()[:-1], _spans["x"].to_list()[1:],
                        strict=False,
                    )
                )
                if _overlap:
                    _notes.append(
                        "_**Splits overlap on this axis**: the acquisitions switch "
                        "medium at different times, so one split's late bins and "
                        "the next one's early bins share an x. They are still "
                        "separate means (hover for the split); narrow to one "
                        "acquisition, or untick stitching, to read either alone._"
                    )
            if _moved.height:
                _notes.append(
                    "_A split's first bin differs between acquisitions by up to "
                    + ", ".join(
                        f"{r['spread']:g} {_unit} ({r['split']})"
                        for r in _moved.iter_rows(named=True))
                    + ": a mean at one x there pools acquisitions at different "
                    "times in that medium._"
                )
            if not _hours and _by_rep["replicate"].n_unique() > 1:
                _notes.append(
                    "_Frame numbers are each acquisition's own: where intervals "
                    "differ, one frame is a different time. Real time compares "
                    "acquisitions on one clock._"
                )
            _constant = sorted({
                str(r) for r in _d.filter(pl.col("time_source") == "constant")
                ["replicate"].to_list()
            }) if _hours and "time_source" in _d.columns else []
            if _constant:
                _notes.append(
                    f"_{len(_constant)} acquisition(s) have no recorded frame times "
                    "(`Tiff/_frame_times.json`), so their hours are frame × the "
                    f"configured interval: {', '.join(_constant)}._"
                )

            _sel = legend_toggle("organism")
            _colour = organism_color(_d)
            _x = alt.X(
                "x:Q",
                title={"hours": "h since imaging began",
                       "split_hours": "h since the split's first measured frame",
                       "frame": "Frame"}[_clock],
                scale=alt.Scale(zero=False, nice=False),
            )
            _y_title = f"{metric_select.value} (h⁻¹)"
            _y = alt.Y("y:Q", title=_y_title)
            _det = [_k] if _k else []
            _levels_all = _d["level_key"].unique().to_list()

            def _lvl_sort(v):
                try:
                    return (0, float(str(v).split(": ")[-1]))
                except ValueError:
                    return (1, str(v))
            _levels = sorted(_levels_all, key=_lvl_sort)
            # A facet needs ONE dataset: every layer lives in one long frame
            # and filters its own rows (as Cell size). The split bands are
            # repeated per level so each panel carries them.
            _bands = (
                pl.concat([
                    _spans.select(["split", "x", "x2"]).with_columns(
                        pl.lit(lv).alias("level_key"))
                    for lv in _levels
                ])
                .with_columns(
                    ((pl.col("x") + pl.col("x2")) / 2).alias("xmid"),
                    pl.lit("band").alias("layer"),
                )
                if _stitch else None
            )
            # Only the plotted columns, values rounded: every row is inlined
            # into the page.
            _all = pl.concat(
                [
                    _by_rep.rename({"value": "y"}).with_columns(
                        pl.lit("acq").alias("layer")),
                    _agg.drop("sd").rename({"mean": "y"}).with_columns(
                        pl.lit("mean").alias("layer")),
                ] + ([_bands] if _bands is not None else []),
                how="diagonal_relaxed",
            ).with_columns(
                pl.col(pl.Float64).round(4),
            )
            _show_acq = replicates_toggle.value
            if _all.height > _ROW_BUDGET and _show_acq:
                _all = _all.filter(pl.col("layer") != "acq")
                _show_acq = False
                _notes.append(
                    "_At this bin there are too many points to draw every "
                    "acquisition's trace on the page; a coarser bin brings them "
                    "back._"
                )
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
                    .mark_line(strokeWidth=1)
                    .encode(
                        x=_x, y=_y, color=_colour,
                        detail=alt.Detail(["replicate:N", "strain_condition:N",
                                           "split:N", "segment:N"]),
                        opacity=fade(_sel, 0.3),
                        tooltip=["organism", "strain_condition", "replicate",
                                 "level_key", "split",
                                 alt.Tooltip("x:Q", title=_unit),
                                 alt.Tooltip("y:Q", title="value")],
                    )
                )
            _mean_det = alt.Detail(
                [f"{c}:N" for c in _det] + ["split:N", "segment:N"])
            _layers.append(
                alt.Chart().transform_filter(alt.datum.layer == "mean")
                .mark_errorbar().encode(
                    x=_x, y=alt.Y("lo:Q", title=_y_title), y2="hi:Q",
                    color=_colour, opacity=fade(_sel), detail=_mean_det,
                )
            )
            _layers.append(
                alt.Chart().transform_filter(alt.datum.layer == "mean")
                .mark_line(point=alt.OverlayMarkDef(size=18), strokeWidth=2.2)
                .encode(
                    x=_x, y=_y, color=_colour, detail=_mean_det,
                    opacity=fade(_sel),
                    tooltip=[c for c in ("organism", "level_key", _k or "organism",
                                         "split", "ci95", "n_acquisitions")
                             if c in _all.columns]
                    + [alt.Tooltip("x:Q", title=_unit),
                       alt.Tooltip("y:Q", title="mean")],
                )
                .add_params(_sel)
            )
            _where = (
                "the splits stitched in order (" + " → ".join(_order) + ")"
                if _stitch else f"split {split_name()}"
            )
            gtime_chart = mo.md(
                f"_{_all.height} points at a {_w:g} {_unit} bin are more than the "
                "page can carry: pick a coarser bin, fewer levels or fewer "
                "acquisitions._"
            ) if _all.height > _ROW_BUDGET else figure(
                alt.layer(*_layers, data=_all)
                .properties(width=820, height=300 if len(_levels) == 1 else 200)
                .facet(row=alt.Row("level_key:N", sort=_levels, title="Level"))
                .resolve_scale(y="shared")
                .properties(title=alt.TitleParams(
                    f"Growth rate over time — the mean of up to {_n_acq} "
                    "acquisition(s) (± 95% CI across acquisitions)",
                    subtitle=f"{_metric_label}; {_where}; {_w:g} {_unit} bins; "
                             "lines break where nothing was measured",
                )),
                f"growth_over_time_{metric_select.value}_"
                + ("stitched" if _stitch else split_name()),
                gtime_font,
            )
    gtime_panel = mo.vstack([
        mo.md("""
        The mean growth rate frame by frame, from `growth_time_analysis`, in the
        sidebar's metric. The bold line is the mean across acquisitions with a
        95% CI. The faint lines are the acquisitions, each averaged over its
        positions.

        Every split keeps its own line, also stitched: nothing is averaged
        across a medium switch.
        """),
        mo.hstack([gtime_axis_select, gtime_bin_select, gtime_stitch_toggle],
                  justify="start", align="center"),
        gtime_level_select,
        gtime_chart,
        *[mo.md(n) for n in _notes],
        mo.md(selection_note(_gt)),
        left_out_note(sel(_gt_out, split=not _stitch),
                      sel(_gt_decl, split=not _stitch), _gt_basis),
        params_disagreement_note(
            _gt, pooled=_gt is not None and not _gt.is_empty()
            and group_key(_gt) != "replicate",
        ),
        mo.md(
            "_Acquisitions whose data-quality verdict is untrustworthy are left "
            "out; a chamber below the sparse-cell gate (or coupled to a sparse "
            "partner, or declared excluded) leaves every mean in that split. "
            "Hours come from each acquisition's recorded frame times._"
        ),
    ])
    return (gtime_panel,)


@app.cell(hide_code=True)
def _(
    cell_group_sql, group_expr, growth_columns, has, leave_declared, leave_sparse,
    mo, position_gate_sql, q, replicate_expr,
):
    #: Every correlation flavour the sweep writes, LABEL -> column. `mo.ui.dropdown`
    #: shows the dict's keys and returns the mapped value, so the readable side has
    #: to be the key — the other way round the control offers column names and
    #: hands back prose.
    RADIUS_METHODS = {
        "Spearman (raw — carries the density confound)": "spearman_corr",
        "Pearson (raw)": "pearson_corr",
        "Spearman, partialling out local density": "spearman_partial_density",
        "Spearman, partialling out own density": "spearman_partial_self",
        "Spearman, within frame": "spearman_within_frame",
        "Pearson, within frame": "pearson_within_frame",
        "Spearman, ring at that radius (annulus)": "spearman_annulus",
        "Pearson, ring at that radius (annulus)": "pearson_annulus",
    }
    #: The sweep is stored per CHAMBER (`position`), so it takes the Growth
    #: panel's gates, as the runner's per-level views do: a declared exclusion,
    #: then the sparse / coupled verdict (the Correlation canvas reads it the
    #: same way, so the two tabs draw the same curve).
    _gate_sel, _gate_join = position_gate_sql("r")
    _group, _group_join = cell_group_sql("r")
    radius = q(
        "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
        + group_expr("e") + " as experiment_group, "
        f"r.channel, {_group} as cell_group, r.split, r.position, "
        "try_cast(r.level as varchar) as level, "
        "try_cast(r.circle_radius_microns as double) as radius_um, "
        + ", ".join(
            f"try_cast(r.{c} as double) as {c}" for c in RADIUS_METHODS.values()
        )
        + f", {_gate_sel} from radius_correlations r join experiments e "
        f"using (experiment_id) {_gate_join} {_group_join} "
        "where e.dq_trustworthy is not false"
    ) if has("radius_correlations", "experiments") else None
    radius, _radius_decl = leave_declared(radius, growth_columns)
    radius, _radius_out, _radius_basis = leave_sparse(radius, growth_columns)
    radius_left_out = (_radius_out, _radius_decl, _radius_basis)
    if radius is None or radius.is_empty():
        radius_method = None
    else:
        radius_method = mo.ui.dropdown(
            options=RADIUS_METHODS,
            value="Spearman (raw — carries the density confound)",
            label="Correlation",
        )
    return RADIUS_METHODS, radius, radius_left_out, radius_method


@app.cell(hide_code=True)
def _(
    alt, fade, figure, group_key, left_out_note, legend_toggle, live, mo,
    organism_color, params_disagreement_note, pl, radius, radius_font,
    radius_left_out, radius_method, sel, selection_note, split_name,
):
    _r = sel(radius)
    #: The replicates this panel averages (`_agg`) are the ones left after the
    #: method's own filter, so the disagreement is judged on that frame.
    _pooled = _r
    if _r is None or _r.is_empty() or radius_method is None:
        radius_chart = mo.md("*Nothing matches the current selection.*")
    else:
        _col = radius_method.value
        _d = _r.filter(_r[_col].is_not_null())
        _pooled = _d
        # One line per (organism, level, compare key) — see the depth profile.
        _k = group_key(_d)
        _trace = ["organism", "level"] + ([_k] if _k and _k != "replicate" else [])
        if _d.is_empty():
            radius_chart = mo.md("_That correlation was not computed here._")
        else:
            _agg = (
                _d.group_by(_trace + ["radius_um", "replicate"])
                .agg(pl.col(_col).mean().alias("_v"))
                .group_by(
                    _trace + ["radius_um"] + (["replicate"] if _k == "replicate" else [])
                )
                .agg(
                    pl.col("_v").mean().alias("correlation"),
                    pl.len().alias("n_replicates"),
                )
                .sort(_trace + ["radius_um"])
            )
            # As the depth profile: the colour is the organism's (its cell
            # type's hue), a level its dash. Coloured by level alone, two
            # strains' lines at one level were told apart only by hovering, so
            # colour follows the cell type. The colour is read
            # from `_d`, which still carries the channel its hue family needs.
            _detail = ["level:N"] + ([f"{_k}:N"] if _k else [])
            _rsel = legend_toggle("organism")
            _enc = (
                {"strokeDash": alt.StrokeDash("level:N", title="Level")}
                if _agg["level"].n_unique() > 1 else {}
            )
            radius_chart = figure(live(
                alt.Chart(_agg)
                .mark_line(point=True, strokeWidth=2.5)
                .encode(
                    x=alt.X("radius_um:Q", title="Interaction radius (µm)"),
                    y=alt.Y("correlation:Q", title="Partner-fraction correlation"),
                    color=organism_color(_d),
                    detail=alt.Detail(_detail),
                    **_enc,
                    tooltip=[c for c in ("organism", "level", _k or "organism",
                                         "radius_um", "correlation", "n_replicates")
                             if c in _agg.columns],
                    opacity=fade(_rsel),
                )
                .properties(
                    width="container", height=340,
                    title="Correlation against radius, averaged over replicates",
                ),
                _rsel,
            ), f"radius_{_col}_{split_name()}", radius_font)
    radius_panel = mo.vstack([
        mo.md("""
        How far away does a neighbour's identity still go with a cell's growth
        rate? The plain correlation also carries crowding. The partial correlations
        remove it, and the ring profile counts each distance once.
        """),
        radius_method if radius_method is not None else mo.md(
            "_No `radius_correlations`. Run `growth_radius_analysis`._"
        ),
        radius_chart,
        params_disagreement_note(_pooled, pooled=group_key(_pooled) != "replicate"),
        mo.md(selection_note(_r)),
        left_out_note(
            sel(radius_left_out[0]), sel(radius_left_out[1]), radius_left_out[2]
        ),
        mo.md(
            "_Acquisitions whose data-quality verdict is untrustworthy are left "
            "out._"
        ),
    ])
    return (radius_panel,)


@app.cell(hide_code=True)
def _(dose_view, growth_src, normalise_toggle, pl, positive_baselines):
    #: The canvas reads the growth frame UNFILTERED by Who (group /
    #: configuration / replicate) on purpose — see the panel's note — but over
    #: the same CELLS as the Growth panel: `growth_src` is the whole chamber or
    #: the sidebar's *Cells within* radius. Until 2026-09-15 it read the
    #: whole-chamber table whatever the radius said, and nothing on the panel
    #: told you (user). Per-replicate means first, because a trace is a curve
    #: over levels and positions are technical replicates. `level` (text) is
    #: the key and `dose` its numeric reading, so a categorical experiment gets
    #: a trace too.
    #:
    #: Each ACQUISITION is put on its own dose by the Growth panel's
    #: `dose_view`, one at a time, because the canvas reaches past the
    #: selection and its traces need not share a dose: a grouping
    #: level apart from the dose becomes `within`, a trace of its own. One that
    #: binds a dose the canvas cannot draw keeps its grouping level, with no
    #: numeric `dose` (never the grouping level read as a dose), and
    #: `canvas_reasons` says why, keyed by (configuration, replicate).
    #: An acquisition left with no level to key a trace on (grouped by nothing,
    #: its dose not drawable or not bound) is offered no trace at all, so its
    #: reason is said above the picker instead: `canvas_unoffered`, by the same
    #: key, and `canvas_unoffered_note`, "" when none.
    canvas_reasons: dict = {}
    canvas_unoffered: dict = {}
    if growth_src is None or growth_src.is_empty():
        canvas_rep = canvas_avg = pl.DataFrame()
    else:
        _d = growth_src.filter(growth_src["value"].is_not_null())
        _acq = "experiment_id" if "experiment_id" in _d.columns else "replicate"
        _parts = []
        for _, _one in _d.group_by(_acq, maintain_order=True):
            _view = dose_view(_one)
            _f = _view["frame"]
            if _view["reason"]:
                _f = _f.with_columns(pl.lit(None, dtype=pl.Float64).alias("dose"))
                for _k in _f.select(["strain_condition", "replicate"]).unique().rows():
                    canvas_reasons[_k] = _view["reason"]
            if _f.filter(pl.col("level").is_not_null()).is_empty():
                for _k in _one.select(["strain_condition", "replicate"]).unique().rows():
                    canvas_unoffered[_k] = _view["reason"] or (
                        "it binds neither a dose nor a grouping level"
                    )
            if "within" not in _f.columns:
                _f = _f.with_columns(pl.lit("").alias("within"))
            if "cell_group" in _f.columns:
                # A trace holds one cell type: a channel with two offers both.
                _f = _f.with_columns(pl.col("cell_group").alias("channel"))
            _parts.append(_f.select(
                "strain_condition", "replicate", "channel",
                # The root split as "", never null: a null key matches nothing
                # in a polars join, so no trace of an unsplit acquisition found
                # its dose-0 mean and Normalise left them all raw.
                # `split_is_selected` reads "" as the root.
                pl.col("split_label").cast(pl.String).fill_null(""),
                pl.col("axis_factor").cast(pl.String).fill_null("(unbound)"),
                "within", pl.col("level").cast(pl.String),
                pl.col("dose").cast(pl.Float64), "value",
            ))
        _d = pl.concat(_parts, how="vertical_relaxed") if _parts else _d
        _d = _d.filter(_d["level"].is_not_null()) if _parts else _d.clear()
        if _d.is_empty():
            canvas_rep = canvas_avg = pl.DataFrame()
        else:
            canvas_rep = _d.group_by(
                ["strain_condition", "replicate", "channel", "split_label",
                 "axis_factor", "within", "level", "dose"]
            ).agg(pl.col("value").mean().alias("value"))
            if normalise_toggle.value:
                # Each trace is divided by its own dose-0 mean: a replicate's, within
                # its grouping level where that is apart from the dose. Only a finite,
                # positive mean divides. A trace without one keeps its raw
                # values, and `normalised` records it. A ratio and a raw h⁻¹ rate must
                # never share an axis or an average.
                _zkeys = ["strain_condition", "replicate", "channel", "split_label",
                          "within"]
                _z, _ = positive_baselines(
                    canvas_rep.filter(pl.col("dose") == 0)
                    .select([*_zkeys, pl.col("value").alias("_z")]),
                    _zkeys,
                )
                canvas_rep = (
                    canvas_rep.join(_z, on=_zkeys, how="left")
                    .with_columns(
                        pl.when(pl.col("_z").is_not_null())
                        .then(pl.col("value") / pl.col("_z"))
                        .otherwise(pl.col("value"))
                        .alias("value"),
                        pl.col("_z").is_not_null().alias("normalised"),
                    )
                    .drop("_z")
                )
            else:
                canvas_rep = canvas_rep.with_columns(
                    pl.lit(False).alias("normalised")
                )
            canvas_avg = (
                # `normalised` is a GROUP KEY, not a passenger: averaging an
                # eligible acquisition with an ineligible one inside a single
                # configuration mixes ratios and rates into one number.
                canvas_rep.group_by(
                    ["strain_condition", "channel", "split_label", "axis_factor",
                     "within", "level", "dose", "normalised"]
                )
                .agg(pl.col("value").mean().alias("value"))
            )
    canvas_unoffered_note = (
        "**Offered no trace:** "
        + " ".join(
            f"{_k[0]} {_k[1]}: {canvas_unoffered[_k].rstrip('.')}."
            for _k in sorted(canvas_unoffered, key=lambda k: (str(k[0]), str(k[1])))
        )
        + " With no grouping level and no dose to draw it on, it has no x."
    ) if canvas_unoffered else ""
    return (
        canvas_avg, canvas_reasons, canvas_rep, canvas_unoffered,
        canvas_unoffered_note,
    )


@app.cell(hide_code=True)
def _(canvas_avg, canvas_rep, growth_scope, mo, split_is_selected, split_name):
    #: A grouping level drawn within the dose (`within`) is a trace of its
    #: own, named at the end of the label.
    def _within(r):
        return f" :: {r['within']}" if r["within"] else ""

    _opts: list[str] = []
    if not canvas_avg.is_empty():
        _keys = ["strain_condition", "channel", "within"]
        _opts += [
            f"AVG :: {r['strain_condition']} :: {r['channel']}{_within(r)}"
            for r in canvas_avg.filter(
                split_is_selected("split_label")
            ).select(_keys).unique().sort(_keys).iter_rows(named=True)
        ]
    if not canvas_rep.is_empty():
        _keys = ["strain_condition", "replicate", "channel", "within"]
        _opts += [
            f"REP :: {r['strain_condition']} :: {r['replicate']} :: {r['channel']}"
            f"{_within(r)}"
            for r in canvas_rep.filter(
                split_is_selected("split_label")
            ).select(_keys).unique().sort(_keys).iter_rows(named=True)
        ]
    canvas_select = mo.ui.multiselect(
        options=_opts, value=[],
        label=f"Add traces to the canvas ({len(_opts)} available in "
              f"{split_name()}, {growth_scope})",
    )
    return (canvas_select,)


@app.cell(hide_code=True)
def _(
    canvas_avg, canvas_reasons, canvas_rep, canvas_select, factor_axis_label,
    has_dose_factor, pl, split_is_selected,
):
    #: Rebuild the selected traces. The label IS the key — parsed back rather
    #: than carried alongside, so a trace on the canvas cannot disagree with its
    #: own name. A fifth (REP) or fourth (AVG) part is the grouping level the
    #: trace is drawn within.
    _frames = []
    _acqs: set = set()
    for _label in canvas_select.value:
        _parts = [s.strip() for s in _label.split(" :: ")]
        if _parts[0] == "AVG" and len(_parts) in (3, 4) and not canvas_avg.is_empty():
            _cond, _chan = _parts[1:3]
            _rep = None
            _src = canvas_avg
        elif _parts[0] == "REP" and len(_parts) in (4, 5) and not canvas_rep.is_empty():
            _cond, _rep, _chan = _parts[1:4]
            _src = canvas_rep.filter(pl.col("replicate") == _rep)
        else:
            continue
        _w = _parts[-1] if len(_parts) == (4 if _rep is None else 5) else ""
        _f = _src.filter(
            (pl.col("strain_condition") == _cond)
            & (pl.col("channel") == _chan)
            & (pl.col("within") == _w)
            & split_is_selected("split_label")
        )
        if not _f.is_empty():
            _acqs |= {k for k in canvas_reasons
                      if k[0] == _cond and (_rep is None or k[1] == _rep)}
            _frames.append(
                _f.select(["axis_factor", "level", "dose", "value", "normalised"])
                .with_columns(pl.lit(_label).alias("trace"))
            )
    canvas_df = pl.concat(_frames) if _frames else pl.DataFrame()
    #: The canvas's x axis over what is PINNED: a dose only when every trace
    #: has one and they are all one factor's; otherwise each trace by its
    #: level, the factor named in the tick when traces vary different things,
    #: and the reason said.
    canvas_axis = {"numeric": False, "title": "Level", "notes": [], "pre_dose": ""}
    if not canvas_df.is_empty():
        _factors = sorted(set(canvas_df["axis_factor"].to_list()))
        _named = [f for f in _factors if f != "(unbound)"]
        canvas_axis["notes"] = [
            f"{_k[0]} {_k[1]}: {canvas_reasons[_k]}" for _k in sorted(_acqs)
        ]
        if len(_factors) > 1:
            canvas_axis["notes"].append(
                "The pinned traces are drawn against different factors ("
                + ", ".join(_factors) + "), which share no axis: each level "
                "is drawn by name, its factor in front."
            )
            canvas_df = canvas_df.with_columns(
                pl.when(pl.col("axis_factor") == "(unbound)").then(pl.col("level"))
                .otherwise(pl.col("axis_factor") + ": " + pl.col("level"))
                .alias("level")
            )
        canvas_axis["numeric"] = (
            canvas_df["dose"].null_count() == 0 and len(_factors) == 1
        )
        canvas_axis["title"] = (
            " / ".join(factor_axis_label(n) for n in _named) if _named
            else ("Dose" if canvas_axis["numeric"] else "Level")
        )
        if not has_dose_factor:
            canvas_axis["pre_dose"] = (
                "_This database predates `experiments.dose_factor`, so each "
                "trace is drawn against its grouping level, which is the dose "
                "only where the acquisition binds `analysis.factors.group_by` "
                "and `analysis.factors.dose` to one factor. Rebuild it with "
                "`friendchip growth-database`._"
            )
    return canvas_axis, canvas_df


@app.cell(hide_code=True)
def _(
    alt,
    canvas_axis,
    canvas_df,
    canvas_font,
    canvas_mixed_note,
    canvas_raw_font,
    canvas_select,
    canvas_unoffered_note,
    fade,
    figure,
    growth_scope,
    legend_toggle,
    level_x,
    live,
    metric_select,
    mo,
    pl,
    split_name,
):
    if canvas_df.is_empty():
        canvas_chart = mo.md(
            "*The canvas starts empty: pick traces above, from any configuration.*"
        )
    else:
        # A dose axis only when EVERY pinned trace has one, all of one factor
        # (`canvas_axis`); otherwise the whole canvas is nominal, through the
        # one door, and the reason is said above it.
        _numeric = canvas_axis["numeric"]
        _raw_title = f"{metric_select.value} (h⁻¹)"

        def _panel(frame, title, y_title, name, font):
            _tsel = legend_toggle("trace")
            _base = alt.Chart(frame).encode(
                opacity=fade(_tsel),
                x=(alt.X("dose:Q", title=canvas_axis["title"]) if _numeric
                   else level_x(canvas_axis["title"])),
                y=alt.Y("value:Q", title=y_title),
                # Coloured by the TRACE, not the channel: the traces here may
                # come from different configurations, so a channel palette
                # would give two different experiments the same colour.
                # Wide enough to show the grouping level at the END of a name.
                color=alt.Color("trace:N", title="Trace",
                                scale=alt.Scale(scheme="category20"),
                                legend=alt.Legend(labelLimit=520)),
                tooltip=["trace", "axis_factor", "level", "value", "normalised"],
            )
            return figure(live((
                _base.mark_line(point=True, strokeWidth=2.5) if _numeric
                else _base.mark_point(size=90, filled=True)
            ).properties(width="container", height=400, title=title), _tsel),
                f"canvas_{name}_{split_name()}", font)

        # A trace with no usable drug-free baseline keeps its RAW values even
        # with Normalise on, so the two units cannot share a y axis and must not
        # share a name. They get one panel each, named, rather than one axis
        # labelled after whichever the toggle says.
        _why = mo.callout(mo.md(
            "**No shared dose axis for these traces:** "
            + " ".join(canvas_axis["notes"])
            + " Traces without a dose are not normalised."
        ), kind="warn") if canvas_axis["notes"] else mo.md(canvas_axis["pre_dose"])
        _norm = canvas_df.filter(pl.col("normalised"))
        _raw = canvas_df.filter(~pl.col("normalised"))
        _head = f"Custom mixed comparison — {split_name()}, {growth_scope}"
        if _norm.is_empty() or _raw.is_empty():
            canvas_chart = mo.vstack([_why, _panel(
                canvas_df, _head,
                "Normalised growth rate" if _raw.is_empty() else _raw_title,
                "normalised" if _raw.is_empty() else "raw", canvas_font,
            )])
        else:
            canvas_chart = mo.vstack([
                _why,
                mo.md(
                    "⚠️ _**Normalise** applied to some traces only: "
                    f"{_norm['trace'].n_unique()} had a usable drug-free baseline "
                    f"and {_raw['trace'].n_unique()} did not (no dose, no dose 0, "
                    "or a zero baseline). Ratios and rates are drawn on separate "
                    "axes._"
                ),
                _panel(_norm, _head + " — normalised", "Normalised growth rate",
                       "normalised", canvas_font),
                _panel(_raw, _head + " — not normalisable", _raw_title,
                       "not_normalisable", canvas_raw_font),
            ])
    canvas_panel = mo.vstack([
        mo.md("""
        Pin any traces from the **whole database** onto one figure: `AVG ::
        <configuration> :: <channel>` or `REP :: <configuration> :: <replicate>
        :: <channel>`.

        The sidebar's metric, split, normalisation and **Cells within** apply.
        Its group, configuration and replicate filters do **not**. Traces that
        share no dose are drawn by level, with the reason above the chart.
        """),
        mo.callout(mo.md(canvas_unoffered_note), kind="warn")
        if canvas_unoffered_note else mo.md(""),
        canvas_mixed_note,
        canvas_select,
        canvas_chart,
        canvas_df,
    ])
    return (canvas_panel,)


@app.cell(hide_code=True)
def _(mo):
    def figure_3d(fig, name, font, frame=None):
        """The figure door for a plotly figure: the same font
        slider and download row as `figure()`, which draws Altair only.

        PNG comes from the figure's own camera button (plotly draws it in the
        browser, at twice the page's pixels; the header carries no headless
        plotly renderer). The page itself, its plotly JSON and the table behind
        it are downloads.
        """
        import re

        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name)).strip("_") or "figure"
        fig.update_layout(font={"size": 12 * (font.value or 100) / 100})
        buttons = [
            mo.download(
                data=lambda: fig.to_html(include_plotlyjs=True).encode(),
                filename=f"{stem}.html", mimetype="text/html", label="HTML",
            ),
            mo.download(
                data=lambda: fig.to_json().encode(),
                filename=f"{stem}.plotly.json", mimetype="application/json",
                label="Plotly JSON",
            ),
        ]
        if frame is not None and not frame.is_empty():
            buttons.append(mo.download(
                data=lambda: frame.write_csv().encode(),
                filename=f"{stem}_data.csv", mimetype="text/csv", label="Data",
            ))
        shown = mo.ui.plotly(fig, config={
            "displaylogo": False,
            "toImageButtonOptions": {"format": "png", "scale": 2, "filename": stem},
        })
        return mo.vstack([
            shown,
            mo.hstack(
                [font, *buttons, mo.md("<small>PNG: the camera button above</small>")],
                justify="start", align="center", gap=0.5, wrap=True,
            ),
        ])

    return (figure_3d,)


@app.cell(hide_code=True)
def _(
    cell_group_sql, growth_columns, has, leave_declared, leave_sparse,
    named_channel_sql, pl, position_gate_sql, q, replicate_expr, split_is_selected,
    with_organism,
):
    #: The correlation canvas's two tables. Like the growth canvas
    #: they are read over the WHOLE database — Who does not narrow them — but
    #: one split at a time, the sidebar's, so no two media are pooled. Both are
    #: per chamber, so both take the Growth panel's gates: a declared exclusion,
    #: then the sparse / coupled verdict, and the data-quality verdict.
    def _cols(table):
        return set(q(f"select * from {table} limit 0").columns)

    def _read(table, alias, select):
        if not has(table, "experiments"):
            return None, (None, None, "")
        _has_scope = "scope" in _cols(table)
        _channel, _channel_join = named_channel_sql(alias)
        _gate_sel, _gate_join = position_gate_sql(alias, _channel)
        _group, _group_join = cell_group_sql(alias, _channel)
        frame = q(
            "select " + replicate_expr("e") + " as replicate, e.strain_condition, "
            f"{alias}.experiment_id, {_channel} as channel, {_group} as cell_group, "
            f"{alias}.split, "
            f"{alias}.position, "
            # scope-door-exempt: template copy (cannot import io.scopes)
            + (f"coalesce(nullif({alias}.scope, ''), 'whole_chamber')"
               # scope-door-exempt: template copy
               if _has_scope else "'whole_chamber'")
            + " as scope, "
            f"try_cast({alias}.level as varchar) as level, {select}, {_gate_sel} "
            f"from {table} {alias} join experiments e using (experiment_id) "
            f"{_channel_join} {_gate_join} {_group_join} "
            "where e.dq_trustworthy is not false"
        )
        if frame is None or frame.is_empty():
            return frame, (None, None, "")
        frame = frame.filter(split_is_selected("split") & pl.col("level").is_not_null())
        frame, _decl = leave_declared(frame, growth_columns)
        frame, _out, _basis = leave_sparse(frame, growth_columns)
        return with_organism(frame), (
            with_organism(_out), with_organism(_decl), _basis
        )

    corr_radius_src, corr_radius_out = _read(
        "radius_correlations", "r",
        "try_cast(r.circle_radius_microns as double) as radius_um, "
        + ", ".join(
            f"try_cast(r.{c} as double) as {c}"
            for c in ("spearman_corr", "pearson_corr", "spearman_partial_density",
                      "spearman_partial_self", "spearman_within_frame",
                      "pearson_within_frame", "spearman_annulus", "pearson_annulus")
        ),
    )
    if corr_radius_src is not None and not corr_radius_src.is_empty():
        # Distance is defined over every cell: the sweep is the whole chamber's.
        # scope-door-exempt: template copy
        corr_radius_src = corr_radius_src.filter(pl.col("scope") == "whole_chamber")
    corr_depth_src, corr_depth_out = _read(
        "depth_correlations", "d",
        "d.correlation_method, try_cast(d.correlation as double) as correlation",
    )
    return corr_depth_out, corr_depth_src, corr_radius_out, corr_radius_src


@app.cell(hide_code=True)
def _(RADIUS_METHODS, corr_depth_src, corr_radius_src, mo, pl):
    def _traces(frame):
        if frame is None or frame.is_empty():
            return set()
        return {
            f"{r['strain_condition']} · {r['organism']} · {r['level']}"
            for r in frame.select(["strain_condition", "organism", "level"])
            .unique().iter_rows(named=True)
        }

    _opts = sorted(_traces(corr_radius_src) | _traces(corr_depth_src))
    corr_trace_select = mo.ui.multiselect(
        options=_opts, value=[],
        label=f"**Traces** — configuration · organism · level ({len(_opts)} in "
        "this split)",
        full_width=True,
    )
    corr_radius_method = mo.ui.dropdown(
        options=RADIUS_METHODS,
        value="Spearman (raw — carries the density confound)",
        label="Radius-sweep correlation",
    )
    _methods = (
        sorted(corr_depth_src["correlation_method"].drop_nulls().unique().to_list())
        if corr_depth_src is not None and not corr_depth_src.is_empty() else []
    )
    corr_depth_method = mo.ui.dropdown(
        options=_methods or ["spearman"],
        value="spearman" if "spearman" in _methods or not _methods else _methods[0],
        label="Depth correlation",
    )

    def _scope_order(token):
        # Interface first (user, 2026-11-14: the interface is the main result),
        # by distance, the both-strains view after the default one; the whole
        # chamber last.
        import re

        m = re.fullmatch(r"interface(_both)?_(\d+(?:\.\d+)?)um", token)
        if m:
            return (0, 1 if m.group(1) else 0, float(m.group(2)))
        return (1, 0, 0.0)

    _scopes = (
        sorted(corr_depth_src.select(pl.col("scope").unique()).to_series().to_list(),
               key=_scope_order)
        if corr_depth_src is not None and not corr_depth_src.is_empty() else []
    )
    corr_depth_scope = mo.ui.dropdown(
        # scope-door-exempt: template copy
        options=_scopes or ["whole_chamber"],
        # scope-door-exempt: template copy
        value=(_scopes or ["whole_chamber"])[0],
        label="Depth-correlation cells",
    )
    return corr_depth_method, corr_depth_scope, corr_radius_method, corr_trace_select


@app.cell(hide_code=True)
def _(
    alt, corr_3d_font, corr_depth_font, corr_depth_method, corr_depth_out,
    corr_depth_scope, corr_depth_src, corr_radius_font, corr_radius_method,
    corr_radius_out, corr_radius_src, corr_trace_select, figure, figure_3d,
    go, left_out_note, level_x, mo, organism_color, pl, split_name,
):
    #: One trace is one (configuration, organism, level); its value at each
    #: point is the mean over ACQUISITIONS of each acquisition's chamber mean,
    #: because chambers are technical replicates of their acquisition.
    _TRACE = ["strain_condition", "organism", "channel", "role", "level"]

    def _picked(frame):
        if frame is None or frame.is_empty():
            return frame
        _keys = frame.with_columns(
            pl.concat_str(
                [pl.col("strain_condition"), pl.col("organism"), pl.col("level")],
                separator=" · ",
            ).alias("trace")
        )
        return _keys.filter(pl.col("trace").is_in(list(corr_trace_select.value)))

    def _collapse(frame, value, keys=()):
        _k = [c for c in _TRACE + ["trace", *keys] if c in frame.columns]
        _by_rep = (
            frame.filter(pl.col(value).is_not_null())
            .group_by(_k + ["replicate"]).agg(pl.col(value).mean().alias("_v"))
        )
        return (
            _by_rep.group_by(_k)
            .agg(
                pl.col("_v").mean().alias("correlation"),
                (pl.col("_v").std() / pl.col("_v").count().sqrt()).alias("sem"),
                pl.len().alias("n_replicates"),
            )
            .with_columns(
                (pl.col("correlation") - pl.col("sem").fill_null(0)).alias("lo"),
                (pl.col("correlation") + pl.col("sem").fill_null(0)).alias("hi"),
            )
            .sort(_k)
        )

    def _level_key(v):
        try:
            return (0, float(v), "")
        except (TypeError, ValueError):
            return (1, 0.0, str(v))

    def _level_order(frame):
        return sorted({str(v) for v in frame["level"].to_list()}, key=_level_key)

    _rad = _picked(corr_radius_src)
    _dep = _picked(corr_depth_src)
    _rcol = corr_radius_method.value
    _rlabel = next(
        (k for k, v in corr_radius_method.options.items() if v == _rcol), _rcol
    )
    _scope = corr_depth_scope.value
    _dmethod = corr_depth_method.value
    _radius_trace = (
        _collapse(_rad, _rcol, ("radius_um",))
        if _rad is not None and not _rad.is_empty() else pl.DataFrame()
    )
    _depth_trace = (
        _collapse(
            _dep.filter((pl.col("scope") == _scope)
                        & (pl.col("correlation_method") == _dmethod)),
            "correlation",
        )
        if _dep is not None and not _dep.is_empty() else pl.DataFrame()
    )

    if not corr_trace_select.value:
        corr_radius_chart = corr_depth_chart = corr_3d_chart = mo.md(
            "*Pick traces above. Mixing configurations is the point: a panel per "
            "configuration, colour the organism, line and marker the level.*"
        )
    else:
        if _radius_trace.is_empty():
            corr_radius_chart = mo.md("_No radius sweep for those traces._")
        else:
            _order = _level_order(_radius_trace)
            _radius_trace = _radius_trace.with_columns(
                (pl.col("radius_um") == pl.col("radius_um").max().over(_TRACE))
                .alias("is_end")
            )
            _base = alt.Chart().encode(
                x=alt.X("radius_um:Q", title="Interaction radius (µm)"),
                color=organism_color(_radius_trace),
                detail="level:N",
                tooltip=["strain_condition", "organism", "level", "radius_um",
                         "correlation", "sem", "n_replicates"],
            )
            corr_radius_chart = figure(
                alt.layer(
                    # Line AND marker carry the level; the markers are their
                    # own layer so the level legend is drawn from them.
                    _base.mark_line(strokeWidth=2.2).encode(
                        y=alt.Y("correlation:Q", title=_rlabel),
                        strokeDash=alt.StrokeDash("level:N", sort=_order,
                                                  legend=None),
                    ),
                    _base.mark_point(filled=True, size=45, opacity=1).encode(
                        y=alt.Y("correlation:Q", title=_rlabel),
                        shape=alt.Shape("level:N", title="Level", sort=_order),
                    ),
                    _base.mark_errorbar().encode(
                        y=alt.Y("lo:Q", title=_rlabel), y2="hi:Q"
                    ),
                    # The level named at each line's end too: in the page the
                    # level legend did not draw beside the organism's. Same
                    # data, filtered, so the facet keeps each label in its panel.
                    _base.mark_text(align="left", dx=7, fontSize=10).encode(
                        y=alt.Y("correlation:Q", title=_rlabel), text="level:N",
                    ).transform_filter("datum.is_end"),
                    data=_radius_trace,
                )
                .properties(width=300, height=300)
                .facet(column=alt.Column("strain_condition:N", title=None))
                .properties(title=f"Correlation against radius — {split_name()}, "
                            "whole chamber"),
                f"correlation_canvas_radius_{_rcol}_{split_name()}", corr_radius_font,
            )
        if _depth_trace.is_empty():
            corr_depth_chart = mo.md(
                f"_No {_dmethod} depth correlation in `{_scope}` for those traces._"
            )
        else:
            _order = _level_order(_depth_trace)
            _numeric_levels = all(_level_key(v)[0] == 0 for v in _order)
            _base = alt.Chart().encode(
                x=level_x("Level", sort=_order),
                color=organism_color(_depth_trace),
                detail="organism:N",
                tooltip=["strain_condition", "organism", "level", "correlation",
                         "sem", "n_replicates"],
            )
            corr_depth_chart = figure(
                alt.layer(
                    (_base.mark_line(point=True, strokeWidth=2.2)
                     if _numeric_levels
                     else _base.mark_point(filled=True, size=70)).encode(
                        y=alt.Y("correlation:Q",
                                title=f"Growth vs depth ({_dmethod})")),
                    _base.mark_errorbar().encode(
                        y=alt.Y("lo:Q", title=f"Growth vs depth ({_dmethod})"),
                        y2="hi:Q",
                    ),
                    data=_depth_trace,
                )
                .properties(width=max(300, 70 * len(_order)), height=300)
                .facet(column=alt.Column("strain_condition:N", title=None))
                .properties(title=f"Growth-vs-depth correlation — {split_name()}, "
                            f"{_scope}"),
                f"correlation_canvas_depth_{_dmethod}_{_scope}_{split_name()}",
                corr_depth_font,
            )
        _joined = (
            _radius_trace.select(_TRACE + ["trace", "radius_um", "correlation"])
            .join(
                _depth_trace.select(
                    _TRACE + [pl.col("correlation").alias("depth_correlation")]
                ),
                on=_TRACE, how="inner",
            )
            if not _radius_trace.is_empty() and not _depth_trace.is_empty()
            else pl.DataFrame()
        )
        if _joined.is_empty():
            corr_3d_chart = mo.md(
                "_The 3D view needs a trace with both a radius sweep and a depth "
                "correlation in the cells chosen._"
            )
        elif go is None:
            corr_3d_chart = mo.callout(
                mo.md("The 3D view needs `plotly`. Install it from the prompt "
                      "`marimo edit` shows, or start the notebook with "
                      "`--sandbox`."),
                kind="danger",
            )
        else:
            _scale = organism_color(_joined).to_dict().get("scale", {})
            _hue = dict(zip(_scale.get("domain", []), _scale.get("range", []),
                            strict=False))
            _dashes = ["solid", "dash", "dot", "longdash", "dashdot", "longdashdot"]
            _marks = ["circle", "diamond", "square", "cross", "x", "circle-open"]
            _order = _level_order(_joined)
            _fig = go.Figure()
            for _t in sorted(_joined["trace"].unique().to_list()):
                _g = _joined.filter(pl.col("trace") == _t).sort("radius_um")
                _i = _order.index(str(_g["level"][0])) % len(_dashes)
                _c = _hue.get(str(_g["organism"][0]), "#5A5A5A")
                _fig.add_trace(go.Scatter3d(
                    x=_g["radius_um"].to_list(),
                    y=_g["depth_correlation"].to_list(),
                    z=_g["correlation"].to_list(),
                    mode="lines+markers", name=_t,
                    line={"color": _c, "width": 5, "dash": _dashes[_i]},
                    marker={"color": _c, "size": 4, "symbol": _marks[_i]},
                ))
            _fig.update_layout(
                height=620,
                title=(f"Radius sweep against depth correlation — {split_name()}"
                       f"<br><sup>{_rlabel}; depth: {_dmethod}, {_scope}</sup>"),
                margin={"l": 0, "r": 0, "t": 70, "b": 0},
                scene_camera={"eye": {"x": 1.7, "y": 1.7, "z": 1.1}},
                # Short axis titles: the scene clips long ones; the method is
                # in the title.
                scene={
                    "xaxis_title": "Radius (µm)",
                    "yaxis_title": "Depth correlation",
                    "zaxis_title": "Radius correlation",
                },
                legend={"title": {"text": "configuration · organism · level"}},
            )
            corr_3d_chart = figure_3d(
                _fig, f"correlation_3d_{_rcol}_{_scope}_{split_name()}", corr_3d_font,
                _joined,
            )

    def _note(left_out):
        _out, _decl, _basis = left_out
        if not _basis or not corr_trace_select.value:
            return mo.md("")
        return left_out_note(_picked(_out), _picked(_decl), _basis)

    corr_panel = mo.vstack([
        mo.md(f"""
        Pin traces from any strain pairing and compare their correlations, in
        the sidebar's split (**{split_name()}**). Each point is the mean over
        acquisitions of their chamber means, ± SEM.

        - **Radius sweep**: the whole chamber's.
        - **Depth correlation**: over the cells chosen below.
        - **3D view**: x the radius, y the trace's depth correlation, z its
          radius-sweep correlation.
        """),
        mo.hstack([corr_radius_method, corr_depth_method, corr_depth_scope],
                  justify="start", wrap=True),
        corr_trace_select,
        corr_radius_chart,
        _note(corr_radius_out),
        corr_depth_chart,
        _note(corr_depth_out),
        corr_3d_chart,
    ])
    return (corr_panel,)


@app.cell(hide_code=True)
def _(mo):
    sql_input = mo.ui.text_area(
        value="select * from experiments order by experiment_group, date",
        label="Query",
        full_width=True,
        rows=4,
    )
    return (sql_input,)


@app.cell(hide_code=True)
def _(con, mo, pl, sql_input):
    if con is None:
        sql_result = pl.DataFrame()
        sql_note = mo.md("_No database open._")
    else:
        try:
            sql_result = pl.DataFrame(con.sql(sql_input.value))
            sql_note = mo.md(f"_{sql_result.height} row(s)._")
        except Exception as exc:  # noqa: BLE001 - boundary
            sql_result = pl.DataFrame()
            sql_note = mo.md(f"⚠️ {exc}")
    sql_panel = mo.vstack([
        mo.md("Every table above and every one this study has. Read-only."),
        sql_input,
        sql_note,
        sql_result,
    ])
    return (sql_panel,)


@app.cell(hide_code=True)
def _(
    canvas_panel,
    corr_panel,
    depth_panel,
    fits_panel,
    get_tab,
    growth_panel,
    gtime_panel,
    iface_panel,
    length_panel,
    ls_panel,
    mo,
    overview_panel,
    pf_panel,
    radius_panel,
    set_tab,
    spread_panel,
    sql_panel,
):
    #: One panel per tab, the sidebar holding every shared control beside them:
    #: a dropdown change redraws the open tab in place, with nothing to scroll
    #: to. The open tab is remembered in `get_tab`/`set_tab` (see that cell).
    panel_tabs = mo.ui.tabs(
        {
            "Overview": overview_panel,
            "Growth": growth_panel,
            "Growth over time": gtime_panel,
            "Growth spread": spread_panel,
            "Dose–response fits": fits_panel,
            "Interface": iface_panel,
            "Interaction model": ls_panel,
            "Depth": depth_panel,
            "Cell size": length_panel,
            "Interaction range": radius_panel,
            "Partner fraction": pf_panel,
            "Canvas": canvas_panel,
            "Correlation canvas": corr_panel,
            "SQL": sql_panel,
        },
        value=get_tab(),
        on_change=set_tab,
        # Only the OPEN tab is serialised. Eagerly, the nine panels for the 27
        # Prototroph + Auxotroph experiments came to 12.4 MB in one output, past
        # marimo's cap on one cell's output (8 MB by default), whose failure mode
        # is the whole tab set replaced by a callout, i.e. the notebook drawing
        # nothing (measured on a large study database). A tab loaded when it is
        # opened does not pass through that cap.
        lazy=True,
    )
    panel_tabs
    return


if __name__ == "__main__":
    app.run()
