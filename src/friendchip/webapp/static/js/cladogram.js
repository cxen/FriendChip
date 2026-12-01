/* cladogram.js — Lineage Cladogram tab (interactive 3-D family tree)
 *
 * Renders the cell-division lineage as a 3-D tree via Plotly (gl3d bundle,
 * vendored + lazy-loaded): X = within-lineage layout, Y = founder lane / channel,
 * Z = frame (time). Markers are coloured by mean growth; clicking one opens that
 * track in the Tracking Viewer.
 */

import { $, api, elsewhereNote, escapeText, renderEmptyState, token } from './utils.js';
import { state } from './state.js';
import { trackingViewerFocus } from './tracking-viewer.js';
import { datasetCascade, scanTrackingDatasets } from './tracking-datasets.js';

const LANE_GAP = 3;       // spacing between channel planes along Y
const PLOTLY_SRC = "/static/vendor/plotly-gl3d.min.js";

const cl = { datasets: [], dataset: null, booted: false };
let plotlyPromise = null;

function cladoStatus(msg, kind = "") {
  const el = $("cladoStatus");
  el.textContent = msg;
  el.className = ("status " + kind).trim();
}

function loadPlotly() {
  if (window.Plotly) return Promise.resolve();
  if (plotlyPromise) return plotlyPromise;
  plotlyPromise = new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = PLOTLY_SRC;
    s.onload = () => resolve();
    s.onerror = () => reject(new Error("Failed to load the 3-D plotting library."));
    document.head.appendChild(s);
  });
  return plotlyPromise;
}

/* ── cascading Position / Channel / Split selectors ──────────────────────────── */

// Shared with the Tracking Viewer (tracking-datasets.js). No match → no
// dataset, and the render says so.
const cascade = datasetCascade(
  { pos: "cladoPos", channel: "cladoChannel", split: "cladoSplit" },
  () => cl.datasets,
  (ds) => {
    cl.dataset = ds;
    cladoRender().catch(err => cladoStatus(err.message, "error"));
  },
);

/* ── rendering ───────────────────────────────────────────────────────────────── */

function cladoTrackParam() {
  if ($("cladoScope").value !== "track") return null;
  const v = parseInt($("cladoTrack").value, 10);
  return Number.isFinite(v) && v > 0 ? v : null;
}

async function cladoRender() {
  if (!cl.dataset) { cladoStatus("No dataset selected.", "error"); return; }
  await loadPlotly();
  cladoStatus(`Loading lineage for ${cl.dataset.pos} / ${cl.dataset.channel}…`);
  const params = new URLSearchParams({ dataset_id: cl.dataset.dataset_id, token });
  const tid = cladoTrackParam();
  if (tid) params.set("track_id", String(tid));
  const res = await api(`/api/tracking/lineage_tree?${params}`);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Failed to load lineage tree.");

  const trees = data.trees || [];
  const lineX = [], lineY = [], lineZ = [];
  const mkX = [], mkY = [], mkZ = [], mkColor = [], mkText = [], mkCustom = [];
  let total = 0;
  let yBase = 0;
  trees.forEach(tree => {
    const base = yBase;
    yBase += (tree.lanes || 1) + LANE_GAP;
    const chLabel = tree.channel || "";
    (tree.nodes || []).forEach(n => {
      total += 1;
      const y = (n.lane || 0) + base;
      // track lifespan segment
      lineX.push(n.x, n.x, null);
      lineY.push(y, y, null);
      lineZ.push(n.z0, n.z1, null);
      // marker at the midpoint, coloured by growth
      mkX.push(n.x);
      mkY.push(y);
      mkZ.push((n.z0 + n.z1) / 2);
      mkColor.push(n.growth == null ? 0 : n.growth);
      // Plotly hovertext is parsed as HTML, so the channel name — a directory
      // name off the experiment tree — is escaped like any other value reaching
      // the DOM. The rest are numbers.
      mkText.push(
        `${escapeText(chLabel)} track ${Number(n.track_id)}<br>frames ${Number(n.z0)}–${Number(n.z1)}` +  // safe-html: numeric coercion + escapeText
        (n.growth == null ? "" : `<br>growth ${Number(n.growth).toFixed(3)}`) +  // safe-html: Number()
        (n.mother ? `<br>mother ${Number(n.mother)}` : "")  // safe-html: Number()
      );
      mkCustom.push([n.track_id, chLabel]);
    });
    (tree.edges || []).forEach(e => {
      const y = (e.lane || 0) + base;
      lineX.push(e.x0, e.x1, null);
      lineY.push(y, y, null);
      lineZ.push(e.z0, e.z1, null);
    });
  });

  if (!total) {
    if (window.Plotly) window.Plotly.purge($("cladoPlot"));
    cladoStatus("No lineage data for this dataset (run tracking + lineage first).", "error");
    return;
  }

  const traces = [
    {
      type: "scatter3d", mode: "lines", x: lineX, y: lineY, z: lineZ,
      line: { color: "rgba(150,150,160,0.55)", width: 2 },
      hoverinfo: "skip", showlegend: false,
    },
    {
      type: "scatter3d", mode: "markers", x: mkX, y: mkY, z: mkZ,
      marker: {
        // Plotly RdBu maps high→red by default; no reversescale → faster growth is red.
        size: 3.5, color: mkColor, colorscale: "RdBu", reversescale: false,
        cmid: 0, showscale: true,
        colorbar: { title: "growth", thickness: 10, len: 0.6 },
      },
      text: mkText, hovertemplate: "%{text}<extra></extra>",
      customdata: mkCustom, showlegend: false,
    },
  ];
  const layout = {
    margin: { l: 0, r: 0, t: 0, b: 0 },
    paper_bgcolor: "rgba(0,0,0,0)",
    scene: {
      xaxis: { title: "lineage layout" },
      yaxis: { title: "lineage / channel" },
      zaxis: { title: "frame" },
    },
  };
  const plotDiv = $("cladoPlot");
  await window.Plotly.react(plotDiv, traces, layout, { displaylogo: false, responsive: true });

  if (!plotDiv._cladoClickBound) {
    plotDiv._cladoClickBound = true;
    plotDiv.on("plotly_click", ev => {
      const pt = ev.points && ev.points[0];
      if (!pt || !pt.customdata || !cl.dataset) return;
      const [trackId, channel] = pt.customdata;
      state.showTab?.("tracking-viewer");
      trackingViewerFocus({
        pos: cl.dataset.pos,
        channel_base: cl.dataset.channel_base,
        split: cl.dataset.split || "",
        track_id: trackId,
        channel: cl.dataset.is_composite ? channel : "",
      }).catch(() => {});
    });
  }
  cladoStatus(`${cl.dataset.name} — ${total} tracks`, "ok");
}

async function cladoBoot() {
  cladoStatus("Scanning for tracking datasets…");
  try {
    await loadPlotly();
    // Re-walks the tree: Reload is a Scan, and the cached walk hid any position
    // tracked after the server started.
    const data = await scanTrackingDatasets();
    cl.datasets = data.datasets || [];
    if (!cl.datasets.length) {
      cascade.clear();
      const note = elsewhereNote();
      cladoStatus(note || data.message || "No tracking data yet.", "error");
      renderEmptyState($("cladoEmpty"), note
        ? { text: note }
        : { text: "Needs the lineage stage's output — run it with run_pipeline.sh.", goto: "run" });
      return;
    }
    if ($("cladoEmpty")) $("cladoEmpty").innerHTML = "";
    cascade.build(cl.datasets[0]);
    cl.booted = true;
  } catch (err) {
    cladoStatus(err.message, "error");
  }
}

export function initCladogram() {
  $("cladoPos").addEventListener("change", () => cascade.updateChannels());
  $("cladoChannel").addEventListener("change", () => cascade.updateSplits());
  $("cladoSplit").addEventListener("change", () => cascade.resolve());
  $("cladoScope").addEventListener("change", () => cladoRender().catch(err => cladoStatus(err.message, "error")));
  $("cladoTrack").addEventListener("change", () => {
    if ($("cladoScope").value === "track") cladoRender().catch(err => cladoStatus(err.message, "error"));
  });
  $("cladoReload").addEventListener("click", () => { cl.booted = false; cladoBoot(); });
  document.querySelector('[data-section="cladogram"]')?.addEventListener("click", () => {
    if (!cl.booted) cladoBoot();
  });
}
