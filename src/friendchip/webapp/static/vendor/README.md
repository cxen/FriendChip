# Vendored third-party assets

The webapp is used over SSH on cluster and lab boxes with no internet, so every
third-party asset it loads lives here. **No CDN, no Google Fonts.**

## plotly-gl3d.min.js

- **Library:** plotly.js — `gl3d` partial bundle (Scatter3d / Surface / Mesh3d +
  the 2-D cartesian traces). The `gl3d` bundle is used instead of the full
  `plotly.min.js` (~4.5 MB) to keep the payload small (~1.7 MB) while still
  providing the interactive 3-D scatter/line traces the Lineage Cladogram needs.
- **Version:** 2.35.2
- **Source:** https://cdn.plot.ly/plotly-gl3d-2.35.2.min.js
- **License:** MIT (Copyright 2012-2024, Plotly, Inc.; the bundle's header).
  `plotly-gl3d.min.js.LICENSE.txt` beside it is the file that header points to: the
  licence notices of the libraries bundled inside it (MIT, plus `ieee754` under
  BSD-3-Clause). Fetched verbatim from
  https://cdn.plot.ly/plotly-gl3d-2.35.2.min.js.LICENSE.txt (sha256
  `1bec2239…afea24`); the bundle itself is byte-identical to the CDN file (sha256
  `79694da6…fd8757`). Upgrade the two together.

Loaded **lazily** — only when the Lineage Cladogram section is first opened
(dynamic `<script>` injection in `static/js/cladogram.js`) — so it never affects
the initial page load. To upgrade, re-download the same `plotly-gl3d-<ver>.min.js`
URL and its `.LICENSE.txt`, and update the version above.

## fonts/

- **Inter 4.1** — `InterVariable.woff2` (upright only; the browser synthesises the
  few `<em>` italics, which is not worth a second 380 KB file). Source:
  https://github.com/rsms/inter/releases/tag/v4.1 (`web/InterVariable.woff2`).
  License: SIL OFL 1.1 (`Inter-LICENSE.txt`).
- **JetBrains Mono 2.304** — `JetBrainsMono-Regular.woff2`, used for paths,
  coordinates and the log. One weight is all those need. Source:
  https://github.com/JetBrains/JetBrainsMono/releases/tag/v2.304
  (`fonts/webfonts/JetBrainsMono-Regular.woff2`). License: SIL OFL 1.1
  (`JetBrainsMono-OFL.txt`).

Declared with `font-display: swap` in `app.css` (`--font-sans` / `--font-mono`), each
with a full system fallback stack, so a missing file degrades to system-ui rather
than blank text.

## ../icons/ui-icons.svg

Not a file in this directory but the same kind of thing: an SVG `<symbol>` sprite
of **Lucide** icons (1.37.0, ISC — `LUCIDE-LICENSE.txt`), the one set for every
interface glyph. Rebuilt by hand from
https://raw.githubusercontent.com/lucide-icons/lucide/main/icons/<name>.svg with
`stroke-width` set to 1.75. `icons/param-icons.svg` is unrelated: those are the
hand-drawn concept diagrams beside parameter labels.
