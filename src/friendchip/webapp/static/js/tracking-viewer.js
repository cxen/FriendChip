/* tracking-viewer.js — the Tracking Viewer tab.
 *
 * The server draws every frame (masks, outlines, centroids, the focused track's
 * highlight) into a PNG, and this module shows those PNGs as plain images. Each
 * image is cached under a render signature (dataset, fill, toggles, focus, bust
 * token), so a plane drawn once under the current options is reused, and the
 * planes ahead of the current one are prefetched. Playback is a chained timer
 * that only blits cached images. Beside the frame: the clicked cell, the
 * focused track's summary and lineage links, a metric-vs-time plot, and the
 * current-frame and track-history tables.
 *
 * Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan): a tracking
 * viewer that steps through the lineage stack and inspects the clicked cell's
 * track. Written for FriendChip from a behaviour specification; see
 * THIRD_PARTY_NOTICES.
 */
import { $, api, elsewhereNote, escapeText, iconSvg, renderEmptyState, token, fillSelect } from './utils.js';
import { datasetCascade, scanTrackingDatasets } from './tracking-datasets.js';

const GROWTH_COLUMN = "growth_rate_sliding_window";
const FILL_LABELS = {
  growth: "Growth (signed)",
  random: "Random",
  growth_rate_all_windows: "Growth (all windows)",
  growth_rate_perHour: "Growth (+/h)",
  area: "Area",
  intensity_mean: "Intensity",
  minor_axis_length: "Minor axis",
  major_axis_length: "Major axis",
};
const PREFETCH_AHEAD = 8;
const MAX_CACHE_BUCKETS = 2;

// Overlay palette — mirrors the server-side colours in tracking_view.py so the
// legend stays in sync with what render_viewer_png actually draws.
const TV_PALETTE = {
  neutral: "#808080",        // _SEQUENTIAL_BASE["neutral"]
  shrink: "#8b0000",         // _DIVERGING_NEG — shrinking (negative growth)
  zero: "rgb(70,70,70)",     // _DIVERGING_MID — ~zero / no value
  outline: "rgb(214,28,118)",// MASK_BORDER_COLOR
  selected: "rgb(255,214,0)",// selected-track fill
};
const SIGNED_FILLS = new Set(["growth", "growth_rate_sliding_window", "growth_rate_all_windows"]);

// How the frame column is sized beside the side panel (px).
const PLANE_MIN_PX = 240;   // the frame is never fitted narrower than this
const SIDE_MIN_PX = 300;    // the side panel's minimum width
const PLANE_GAP_PX = 16;    // gap kept beside the frame
const AREA_PAD_PX = 20;     // the canvas area's horizontal padding

const ROWS_CACHE_MAX = 800;  // per-plane row tables kept for the open dataset

// The keys a clicked cell shows in the Selection panel, in this order.
const PICK_KEYS = ["channel", "trackID", "frame", "x", "y", "area", "growth_rate_perHour", GROWTH_COLUMN];

const PANEL_NONE = '<div style="color:var(--text-muted);font-size:12px;">None</div>';
const TABLE_NONE = '<tbody><tr><td style="color:var(--text-muted)">No rows</td></tr></tbody>';

const tvPlaneCanvas = $("tvCanvas");
const tvPlaneCtx = tvPlaneCanvas.getContext("2d");

const tv = {
  datasets: [],            // descriptors from the last successful scan
  dataset: null,           // the open descriptor
  datasetEpoch: 0,         // bumped on every open; a late answer for an older one is dropped
  frame: 0,                // current STACK INDEX, never a frame number
  pickedTrack: null,       // focused track id as a string
  pickedChannel: "",       // the focus's channel on an overlay ("" otherwise)
  scale: 1,                // last paint's fit × zoom; a click maps back through it
  zoom: 1.75,
  trackHistory: [],        // the focused track's rows, server order
  trackSummary: {},
  trackNav: null,          // the focused track's `navigation` (stack indices)
  image: new Image(),      // what is drawn, or awaited
  frameReady: false,       // `image` has loaded and may be drawn
  booted: false,           // a scan has found at least one dataset
  frameCache: new Map(),   // signature → (plane → image)
  rowsCache: new Map(),    // plane → {rows, columns}
  bustToken: Date.now(),
  playing: false,
  playTimer: null,
  fps: 15,
  pendingTrack: null,      // {id, channel} to focus once a cross-linked dataset is open
  plotRaf: null,
};

/* ── active dataset, status line, requests ───────────────────────────────────── */

function tvActiveId() {
  return tv.dataset ? tv.dataset.dataset_id : "";
}

function tvIsOverlay() {
  return Boolean(tv.dataset && tv.dataset.is_composite);
}

// The channels a dataset draws: an overlay's two in its draw order (the
// prototroph first, by cell type — any fluorophores), else its one.
function tvDatasetChannels(d = tv.dataset) {
  if (!d) return [];
  return d.is_composite ? (d.channels || []) : [d.channel_base].filter(Boolean);
}

// The channel a track id means: an overlay holds both, and defaults to its first.
function tvTrackChannel() {
  return tvIsOverlay() ? (tv.pickedChannel || tvDatasetChannels()[0] || "") : "";
}

function tvSay(message, kind = "") {
  const bar = $("tvStatus");
  bar.textContent = message;
  bar.className = kind ? `status ${kind}` : "status";
}

function tvRoute(path, fields) {
  return `${path}?${new URLSearchParams(fields)}`;
}

// GET one JSON route. The body is parsed before the status is looked at: an
// error answer carries its reason in `error`.
async function tvAsk(path, fields) {
  const reply = await api(tvRoute(path, fields));
  const payload = await reply.json();
  return { ok: reply.ok, payload };
}

// The image of one plane under a render signature. The bust token comes from
// the signature, so an image cached under it keeps that token.
function tvPlaneUrl(plane, signature) {
  const flag = (id) => ($(id).checked ? "1" : "0");
  const fields = {
    dataset_id: tvActiveId(),
    frame: String(plane),
    fill_mode: $("tvFill").value,
    show_image: flag("tvShowImg"),
    mask_borders: flag("tvBorders"),
    daughter_tracks: flag("tvDaughters"),
    lineage_tracks: flag("tvLineage"),
    show_centroids: flag("tvCentroids"),
    alpha: $("tvAlpha").value,
    t: signature.split("|").pop(),
    token,
  };
  if (tv.pickedTrack) {
    fields.track_id = tv.pickedTrack;
    const channel = tvTrackChannel();
    if (channel) fields.selected_channel = channel;
  }
  return tvRoute("/api/tracking/frame.png", fields);
}

/* ── render signature + frame cache ──────────────────────────────────────────── */

function tvRenderSig() {
  return [
    tvActiveId(),
    $("tvFill").value,
    $("tvShowImg").checked ? 1 : 0,
    $("tvBorders").checked ? 1 : 0,
    $("tvDaughters").checked ? 1 : 0,
    $("tvLineage").checked ? 1 : 0,
    $("tvCentroids").checked ? 1 : 0,
    $("tvAlpha").value,
    tv.pickedTrack || "",
    tvTrackChannel(),
    tv.bustToken,
  ].join("|");
}


function tvCacheBucket(sig) {
  let bucket = tv.frameCache.get(sig);
  if (!bucket) {
    bucket = new Map();
    tv.frameCache.set(sig, bucket);
    while (tv.frameCache.size > MAX_CACHE_BUCKETS) {
      const oldest = tv.frameCache.keys().next().value;
      tv.frameCache.delete(oldest);
    }
  }
  return bucket;
}

function tvFrameImage(frame, sig) {
  const bucket = tvCacheBucket(sig);
  let img = bucket.get(frame);
  if (!img) {
    img = new Image();
    img.src = tvPlaneUrl(frame, sig);
    bucket.set(frame, img);
  }
  return img;
}

function tvPrefetch(sig) {
  if (!tv.dataset) return;
  const max = tv.dataset.frames - 1;
  for (let i = 1; i <= PREFETCH_AHEAD; i++) {
    const f = tv.frame + i;
    if (f > max) break;
    tvFrameImage(f, sig);  // created + cached, loads in the background
  }
}

/* ── side-panel rendering ────────────────────────────────────────────────────── */

// How one JSON value reads in a panel or a table cell: a fraction to three
// decimals, a missing value as nothing, anything else as JavaScript spells it.
function tvShown(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "number" && !Number.isInteger(value)) return value.toFixed(3);
  return String(value);
}

// Key/value pairs into a `.tv-kv` grid, whose odd children are the keys.
// A missing value is left out; 0, false and [] are values.
function tvFillPairs(elementId, object) {
  const shown = Object.entries(object || {})
    .filter(([, value]) => value !== null && value !== undefined && value !== "");
  $(elementId).innerHTML = shown.length
    ? shown.map(([key, value]) => `<div>${escapeText(key)}</div><div>${escapeText(tvShown(value))}</div>`).join("")
    : PANEL_NONE;
}

// Rows under the server's own column list (the client never orders columns);
// the focused track's rows are marked.
function tvFillTable(elementId, rows, columns) {
  const order = columns || [];
  const list = rows || [];
  if (!list.length || !order.length) {
    $(elementId).innerHTML = TABLE_NONE;
    return;
  }
  const focus = tv.pickedTrack;
  const header = order.map(name => `<th>${escapeText(name)}</th>`).join("");
  const lines = list.map((record) => {
    const hit = Boolean(focus) && Number(record.trackID) === Number(focus);
    const tds = order.map(name => `<td>${escapeText(tvShown(record[name]))}</td>`).join("");
    // safe-html: `tds` is the cell markup built just above, every value escaped.
    return `<tr${hit ? ' class="tv-selected"' : ""}>${tds}</tr>`;
  }).join("");
  // safe-html: `header` and `lines` are markup built above from escaped values.
  $(elementId).innerHTML = `<thead><tr>${header}</tr></thead><tbody>${lines}</tbody>`;
}

function tvChip(tid) {
  return `<button class="tv-chip" data-tid="${escapeText(String(tid))}">${escapeText(String(tid))}</button>`;
}

function tvRenderLineagePanel(summary) {
  const el = $("tvLineagePanel");
  if (!tv.pickedTrack || !summary) {
    el.innerHTML = '<div class="hint" style="margin:0;">Select a cell or track to see its lineage.</div>';
    return;
  }
  const sections = [];
  const mother = summary.trackID_mother;
  if (mother) sections.push(`<div class="tv-lin-row"><span>Mother</span><div>${tvChip(mother)}</div></div>`);
  const daughters = [summary.trackID_d1, summary.trackID_d2].filter(v => v);
  if (daughters.length) {
    // safe-html: tvChip escapes the id it renders.
    sections.push(`<div class="tv-lin-row"><span>Daughters</span><div>${daughters.map(tvChip).join("")}</div></div>`);
  }
  const lineage = (summary.lineage_tracks || []).filter(v => Number(v) !== Number(tv.pickedTrack));
  if (lineage.length) {
    // safe-html: a count, and tvChip escapes each id.
    sections.push(`<div class="tv-lin-row"><span>Lineage (${lineage.length})</span><div>${lineage.map(tvChip).join("")}</div></div>`);
  }
  el.innerHTML = sections.length
    ? sections.join("")
    : '<div class="hint" style="margin:0;">No mother/daughter links for this track.</div>';
}



/* ── canvas drawing ──────────────────────────────────────────────────────────── */

// Fit the frame to the room the side panel leaves, times the zoom, and draw it.
// Everything on it (centroids, outlines, highlights) is already in the PNG.
function tvPaint() {
  if (!tv.dataset || !tv.frameReady) return;
  const layout = tvPlaneCanvas.closest(".tv-body");
  const room = (layout || tvPlaneCanvas.parentElement).clientWidth;
  const usable = Math.max(PLANE_MIN_PX, room - SIDE_MIN_PX - PLANE_GAP_PX - AREA_PAD_PX);
  const fit = Math.min(1, usable / tv.dataset.width);
  tv.scale = fit * tv.zoom;
  const pw = Math.max(1, Math.round(tv.dataset.width * tv.scale));
  const ph = Math.max(1, Math.round(tv.dataset.height * tv.scale));
  tvPlaneCanvas.width = pw;
  tvPlaneCanvas.height = ph;
  tvPlaneCanvas.style.width = `${pw}px`;
  tvPlaneCanvas.style.height = `${ph}px`;
  if (layout) {
    const column = Math.min(pw + AREA_PAD_PX + PLANE_GAP_PX,
      Math.max(PLANE_MIN_PX + AREA_PAD_PX, room - SIDE_MIN_PX));
    layout.style.gridTemplateColumns = `${Math.round(column)}px minmax(${SIDE_MIN_PX}px, 1fr)`;
  }
  tvPlaneCtx.clearRect(0, 0, pw, ph);
  tvPlaneCtx.drawImage(tv.image, 0, 0, pw, ph);
}

// Zero and non-numbers mean "no value" and give the default zoom.
function tvApplyZoom(value) {
  const asked = Number(value) || 1.75;
  tv.zoom = Math.min(8, Math.max(0.25, asked));
  $("tvZoom").value = String(tv.zoom);
  $("tvZoomLabel").textContent = `${Math.round(tv.zoom * 100)}%`;
  tvPaint();
}

// The label-image pixel under a click, through the scale of the last paint
// (the server clamps it to the image).
function tvPixelAt(event) {
  const box = tvPlaneCanvas.getBoundingClientRect();
  return {
    x: Math.round((event.clientX - box.left) / tv.scale),
    y: Math.round((event.clientY - box.top) / tv.scale),
  };
}

/* ── frame loading ───────────────────────────────────────────────────────────── */

// Make the current plane's image the one on screen: drawn now if it has
// loaded, else when it does. The handlers are properties, so the latest
// caller's wins on a shared cached image. The prefetch is requested after it.
function tvShowPlane() {
  if (!tv.dataset) return;
  const signature = tvRenderSig();
  const picture = tvFrameImage(tv.frame, signature);
  tv.image = picture;
  if (picture.complete && picture.naturalWidth) {
    tv.frameReady = true;
    tvPaint();
  } else {
    tv.frameReady = false;
    picture.onload = () => {
      if (tv.image !== picture) return;
      tv.frameReady = true;
      tvPaint();
    };
    picture.onerror = () => {
      if (tv.image === picture) tvSay("Could not load frame image.", "error");
    };
  }
  tvPrefetch(signature);
}

// One plane's rows, cached. An answer that arrives after another dataset was
// opened is returned but not cached (the datasetEpoch moved on).
async function tvPlaneRows(plane) {
  if (tv.rowsCache.has(plane)) return tv.rowsCache.get(plane);
  const era = tv.datasetEpoch;
  const { ok, payload } = await tvAsk("/api/tracking/frame_rows",
    { dataset_id: tvActiveId(), frame: String(plane) });
  if (!ok) throw new Error(payload.error || "Failed to load frame rows.");
  const fresh = { rows: payload.rows || [], columns: payload.columns || [] };
  if (tv.datasetEpoch !== era) return fresh;
  tv.rowsCache.set(plane, fresh);
  while (tv.rowsCache.size > ROWS_CACHE_MAX) tv.rowsCache.delete(tv.rowsCache.keys().next().value);
  return fresh;
}

// The Current Frame table, unless the plane or the dataset (datasetEpoch)
// changed while the rows were on their way.
async function tvShowPlaneRows() {
  const plane = tv.frame;
  const era = tv.datasetEpoch;
  const got = await tvPlaneRows(plane);
  if (tv.frame !== plane || tv.datasetEpoch !== era) return;
  tvFillTable("tvFrameTable", got.rows, got.columns);
}


// tv.frame is a STACK INDEX; track rows and the summary carry frame NUMBERS, which
// coincide only on legacy data (a split can start at 200 and have gaps). The server
// does the conversion and sends it as `navigation` with the track — never
// infer an offset here.
function tvNavIndex(key) {
  const v = tv.trackNav ? tv.trackNav[key] : null;
  return v === null || v === undefined || !Number.isFinite(Number(v)) ? null : Number(v);
}

// Frame NUMBER shown on stack plane `idx` (identity when the stack is unnumbered).
function tvFrameNumberAt(idx) {
  const nums = tv.trackNav && tv.trackNav.frame_numbers;
  return Array.isArray(nums) && idx >= 0 && idx < nums.length ? Number(nums[idx]) : idx;
}

// Stack plane where the selected cell's daughters first appear (the plane after
// the mother's last), or null if the selected track has no daughters. Mother and
// daughters never share a frame, so this is the plane to view to see the division.
function tvDivisionFrame() {
  if (!tv.dataset) return null;
  return tvNavIndex("division_index");
}

function tvUpdateDivisionButton() {
  const btn = $("tvJumpDivision");
  if (btn) btn.style.display = tvDivisionFrame() !== null ? "" : "none";
}

// Everything that follows the current plane. Synchronous: the image goes
// first and is never held up by the table, whose rows load in the background
// and report their own failure.
function tvRedraw() {
  if (!tv.dataset) return;
  $("tvSlider").value = String(tv.frame);
  $("tvFrameNum").value = String(tv.frame);
  tvShowPlane();
  tvFillPairs("tvSelection", tv.pickedTrack
    ? { trackID: tv.pickedTrack, channel: tv.pickedChannel || undefined }
    : {});
  tvSay(`${tv.dataset.name} | frame ${tv.frame + 1} / ${tv.dataset.frames}`, "ok");
  tvShowPlaneRows().catch(err => tvSay(err.message, "error"));
}

// Go to a stack plane; anything unreadable is plane 0.
function tvGoTo(value) {
  tvStopPlay();
  const asked = parseInt(value, 10);
  const last = tv.dataset ? tv.dataset.frames - 1 : 0;
  tv.frame = Math.max(0, Math.min(last, Number.isNaN(asked) ? 0 : asked));
  tvRedraw();
}

// Focus a track (a falsy id clears the focus). On an overlay the id is read in
// `channel`, else in the channel already focused, else the overlay's first. A failed load
// leaves the new id focused and the panels as they were.
async function tvFocusTrack(trackId, channel = "") {
  if (!trackId) {
    tv.pickedTrack = null;
    tv.pickedChannel = tvTrackChannel();
    tv.trackHistory = [];
    tv.trackSummary = {};
    tv.trackNav = null;
    $("tvTrackId").value = "";
    tvShowTrack([]);
    return;
  }
  tv.pickedTrack = String(trackId);
  tv.pickedChannel = tvIsOverlay() ? (channel || tvTrackChannel()) : "";
  $("tvTrackId").value = tv.pickedTrack;
  const fields = { dataset_id: tvActiveId(), track_id: tv.pickedTrack };
  if (tv.pickedChannel) fields.channel = tv.pickedChannel;
  const { ok, payload } = await tvAsk("/api/tracking/track", fields);
  if (!ok) throw new Error(payload.error || "Failed to load track.");
  tv.trackHistory = payload.rows || [];
  tv.trackSummary = payload.summary || {};
  tv.trackNav = payload.navigation || null;
  tvShowTrack(payload.columns || []);
}

// The focused track's panels in their fixed order, then the frame, whose
// highlight follows the focus.
function tvShowTrack(columns) {
  tvFillPairs("tvTrackInfo", tv.trackSummary);
  tvRenderLineagePanel(tv.pickedTrack ? tv.trackSummary : null);
  tvFillTable("tvTrackTable", tv.trackHistory, columns);
  tvRenderTrackPlot();
  tvUpdateDivisionButton();
  tvShowPlane();
}

/* ── playback ────────────────────────────────────────────────────────────────── */

function tvStopPlay() {
  if (tv.playTimer) { clearTimeout(tv.playTimer); tv.playTimer = null; }
  if (tv.playing) {
    tv.playing = false;
    $("tvPlay").innerHTML = iconSvg("play");
    $("tvPlay").setAttribute("aria-label", "Play");
    // Settle: refresh the per-frame table that we skipped during play.
    tvShowPlaneRows().catch(() => {});
  }
}

function tvStartPlay() {
  if (!tv.dataset || tv.playing) return;
  tv.playing = true;
  $("tvPlay").innerHTML = iconSvg("pause");
  $("tvPlay").setAttribute("aria-label", "Pause");
  tvPlayTick();
}

function tvTogglePlay() {
  if (tv.playing) tvStopPlay(); else tvStartPlay();
}

function tvPlayTick() {
  if (!tv.playing || !tv.dataset) return;
  const max = tv.dataset.frames - 1;
  const next = tv.frame >= max ? 0 : tv.frame + 1;
  tv.frame = next;
  $("tvSlider").value = String(next);
  $("tvFrameNum").value = String(next);
  const sig = tvRenderSig();
  const img = tvFrameImage(next, sig);
  const draw = () => {
    if (tv.frame !== next) return;
    tv.image = img;
    tv.frameReady = true;
    // Centroids are baked into the PNG, so playback is pure image blitting —
    // no per-frame table fetch to stall on. The table refreshes on stop.
    tvPaint();
    tvSay(`${tv.dataset.name} | frame ${next + 1} / ${tv.dataset.frames}`, "ok");
  };
  if (img.complete && img.naturalWidth) draw();
  else img.onload = draw;
  tvPrefetch(sig);
  // Chained (not interval) so a slow frame never queues up backlog.
  tv.playTimer = setTimeout(tvPlayTick, Math.max(20, 1000 / tv.fps));
}

/* ── data selection (Position / Channel / Split) ─────────────────────────────── */

// Shared with the Lineage Cladogram (tracking-datasets.js). No match keeps the
// dataset already on screen; a match that is already loaded is not reloaded.
const tvCascade = datasetCascade(
  { pos: "tvPos", channel: "tvChannel", split: "tvSplit" },
  () => tv.datasets,
  (ds) => {
    if (ds && (!tv.dataset || ds.dataset_id !== tv.dataset.dataset_id)) tvOpenDataset(ds);
  },
);

/* ── fill options ────────────────────────────────────────────────────────────── */

// Growth, the dataset's own per-cell columns, Random. Growth stays listed on a
// dataset without growth data, disabled and saying why: a table lineage built
// without cell properties is named, with the server's note on the menu.
function tvFillOptions(descriptor) {
  const menu = $("tvFill");
  const kept = menu.value;
  const choices = [
    "growth",
    ...(descriptor.fill_columns || []).filter(col => col !== GROWTH_COLUMN),
    "random",
  ];
  fillSelect(menu, choices, choice => FILL_LABELS[choice] || choice);
  const note = descriptor.cell_props_note || "";
  menu.title = note;
  const hasGrowth = Boolean(descriptor.has_growth_data);
  if (!hasGrowth) {
    const growthChoice = menu.options[0];
    growthChoice.disabled = true;
    growthChoice.textContent = note
      ? "Growth (lineage ran without cell properties)"
      : "Growth (run growth_analysis first)";
  }
  menu.value = choices.includes(kept) ? kept : (hasGrowth ? "growth" : "random");
}

/* ── dataset lifecycle ───────────────────────────────────────────────────────── */

// Ask the server to load the dataset into memory before the first frame.
async function tvWarmDataset() {
  if (!tv.dataset) return;
  tvSay(`Loading ${tv.dataset.name} into memory…`);
  const { ok, payload } = await tvAsk("/api/tracking/select", { dataset_id: tvActiveId() });
  if (!ok) throw new Error(payload.error || "Preload failed.");
  tvSay(payload.message || "Loaded.", payload.cached ? "ok" : "");
}

// Open a dataset at plane 0 with nothing focused, then the track a cross-link
// left pending. The order is behaviour: it fixes the request order.
async function tvOpenDataset(descriptor) {
  tvStopPlay();
  tv.datasetEpoch += 1;
  tv.dataset = descriptor;
  tv.frame = 0;
  tv.pickedTrack = null;
  tv.pickedChannel = descriptor.is_composite ? (tvDatasetChannels(descriptor)[0] || "") : "";
  tv.trackHistory = [];
  tv.trackSummary = {};
  tv.bustToken = Date.now();
  tv.frameCache.clear();
  tv.rowsCache.clear();
  $("tvTrackId").value = "";
  for (const id of ["tvSlider", "tvFrameNum"]) {
    $(id).min = "0";
    $(id).max = String(descriptor.frames - 1);
  }
  tvFillPairs("tvTrackInfo", {});
  tvFillPairs("tvSelection", {});
  tvRenderLineagePanel(null);
  tvUpdateDivisionButton();
  tvRenderTrackPlot();
  tvFillOptions(descriptor);
  if (!$("tvLegend").hidden) tvBuildLegend();
  tvApplyZoom(1.75);
  try {
    await tvWarmDataset();
    tvRedraw();
  } catch (err) {
    tvSay(err.message, "error");
    return;
  }
  const waiting = tv.pendingTrack;
  if (!waiting) return;
  tv.pendingTrack = null;
  try {
    await tvFocusTrack(waiting.id, waiting.channel);
  } catch (err) {
    tvSay(err.message, "error");
  }
}


/* Open a specific track in the viewer (cross-link from the Lineage Cladogram). */
export async function trackingViewerFocus(sel) {
  if (!tv.booted) { await tvLaunch(); }
  const ds = tv.datasets.find(d =>
    d.pos === sel.pos && d.channel_base === sel.channel_base && (d.split || "") === (sel.split || ""));
  if (!ds) return;
  const tid = sel.track_id ? Number(sel.track_id) : null;
  if (tv.dataset && tv.dataset.dataset_id === ds.dataset_id) {
    if (tid) await tvFocusTrack(tid, sel.channel || "").catch(() => {});
    return;
  }
  tv.pendingTrack = tid ? { id: tid, channel: sel.channel || "" } : null;
  tvCascade.build(ds);  // resolves to ds → tvOpenDataset → loads pendingTrack
}

// A click on the frame: the cell under it into the Selection panel, then its
// track. Background shows the clicked pixel.
async function tvPickAt(event) {
  if (!tv.dataset || !tv.frameReady) return;
  tvStopPlay();
  const { x, y } = tvPixelAt(event);
  const { ok, payload } = await tvAsk("/api/tracking/cell",
    { dataset_id: tvActiveId(), frame: String(tv.frame), x: String(x), y: String(y) });
  if (!ok) {
    tvSay(payload.error || "Cell lookup failed.", "error");
    return;
  }
  if (!payload.track_id) {
    tvFillPairs("tvSelection", { x, y });
    tvSay("Background.");
    return;
  }
  const found = payload.rows || [];
  const cell = found.length
    ? found[0]
    : { trackID: payload.track_id, channel: payload.channel, x, y };
  const picked = {};
  for (const key of PICK_KEYS) {
    if (cell[key] !== undefined && cell[key] !== null) picked[key] = cell[key];
  }
  tvFillPairs("tvSelection", picked);
  try {
    await tvFocusTrack(payload.track_id, payload.channel || cell.channel || "");
  } catch (err) {
    tvSay(err.message, "error");
  }
}

// Scan for datasets and open the first, or show the empty state.
async function tvLaunch() {
  tvSay("Scanning for tracking datasets…");
  try {
    const answer = await scanTrackingDatasets();
    tv.datasets = answer.datasets || [];
    if (tv.datasets.length) tvShowFound();
    else tvShowNothing(answer.message);
  } catch (err) {
    tvSay(err.message, "error");
  }
}

function tvShowFound() {
  const placeholder = $("tvEmpty");
  if (placeholder) {
    placeholder.hidden = true;
    tvPlaneCanvas.parentElement.classList.remove("is-empty");
  }
  tvCascade.build(tv.datasets[0]);  // opens it unless it is already open
  tv.booted = true;
}

// Nothing to show: say so, and where tracking data comes from.
function tvShowNothing(serverMessage) {
  tvCascade.clear();
  $("tvFill").replaceChildren();
  const away = elsewhereNote();
  tvSay(away || serverMessage || "No tracking data yet.", "error");
  const placeholder = $("tvEmpty");
  if (!placeholder) return;
  placeholder.hidden = false;
  tvPlaneCanvas.parentElement.classList.add("is-empty");
  renderEmptyState(placeholder, away ? { text: away } : {
    text: "Nothing under Tracking/ yet — run tracking with run_pipeline.sh.",
    goto: "run",
  });
}

function tvReloadFrame() {
  // Force a fresh fetch (e.g. on-disk changed): drop cached images + new bust token.
  tv.bustToken = Date.now();
  tv.frameCache.clear();
  tv.rowsCache.clear();
  tvRedraw();
}

function tvOnRenderOptionChange() {
  tvStopPlay();
  if (!$("tvLegend").hidden) tvBuildLegend();
  tvRenderTrackPlot();  // Fill change may switch the plotted metric / its visibility
  tvShowPlane();
}

/* ── fill legend popover ─────────────────────────────────────────────────────── */

// Colour follows the cell type: the server resolves each channel's
// colour and legend from the dataset's own position's sheet row and sends them
// with the dataset, a fluorophore colour for a channel it does not describe.
function tvLookup(table, ch) {
  if (!table || !ch) return null;
  const want = String(ch).toLowerCase();
  for (const [k, v] of Object.entries(table)) if (k.toLowerCase() === want && v) return v;
  return null;
}

function tvChannelTint(ch) {
  return tvLookup(tv.dataset && tv.dataset.channel_colours, ch) || TV_PALETTE.neutral;
}

function tvChannelName(ch) {
  return tvLookup(tv.dataset && tv.dataset.channel_legends, ch) || ch;
}

function tvChannelSwatches() {
  const chans = tvDatasetChannels().filter(ch => tvLookup(tv.dataset.channel_colours, ch));
  if (!chans.length) return [["cells", TV_PALETTE.neutral]];
  return chans.map(ch => [tvChannelName(ch), tvChannelTint(ch)]);
}

function tvLegendRow(color, html) {
  // safe-html: both arguments are markup this module composes from TV_PALETTE
  // and FILL_LABELS — every call site below passes literals.
  return `<div class="tv-legend-row"><span class="tv-legend-sw" style="background:${color}"></span><span>${html}</span></div>`;
}

function tvBuildLegend() {
  const fill = $("tvFill").value;
  const chans = tvChannelSwatches();
  let title;
  let rows = "";
  if (SIGNED_FILLS.has(fill)) {
    title = FILL_LABELS[fill] || "Growth (signed)";
    // safe-html: `n` is a swatch name from tvChannelSwatches() — literals only.
    chans.forEach(([n, c]) => { rows += tvLegendRow(c, `<b>${n}</b> growing — brighter = faster`); });
    rows += tvLegendRow(TV_PALETTE.shrink, "<b>Shrinking</b> — negative growth (either channel)");
    rows += tvLegendRow(TV_PALETTE.zero, "Near-zero, or no growth value yet");
  } else if (fill === "random") {
    title = "Random";
    rows += tvLegendRow("linear-gradient(90deg,#c0504d,#4f81bd,#9bbb59)",
      "Each cell an arbitrary colour keyed by track ID");
  } else {
    title = FILL_LABELS[fill] || fill;
    // safe-html: as above — tvChannelSwatches() returns fixed names.
    chans.forEach(([n, c]) => { rows += tvLegendRow(c, `<b>${n}</b> — darker = lower, brighter = higher`); });
    rows += tvLegendRow(TV_PALETTE.zero, "No value for this cell");
  }
  rows += tvLegendRow(TV_PALETTE.outline, "Cell outlines");
  rows += tvLegendRow(TV_PALETTE.selected, "Selected track (red outline)");
  const note = $("tvShowImg").checked
    ? '<p class="tv-legend-note">Black / grey background is the raw image showing through the overlay (lower the Overlay slider to dim it).</p>'
    : '<p class="tv-legend-note">Image is hidden — masks shown at full opacity on a black background.</p>';
  // safe-html: `rows` and `note` are markup assembled just above from literals;
  // the one data-derived value, `title`, is escaped.
  $("tvLegend").innerHTML = `<p class="tv-legend-title">${escapeText(title)}</p>${rows}${note}`;
}

function tvToggleLegend(force) {
  const el = $("tvLegend");
  const show = force === undefined ? el.hidden : force;
  if (show) tvBuildLegend();
  el.hidden = !show;
  $("tvLegendBtn").setAttribute("aria-expanded", show ? "true" : "false");
}

/* ── selected-track metric-vs-time plot (follows the Fill option) ────────────── */

// Resolve the current Fill selection to the column the plot should trace.
function tvPlotMetric() {
  const fill = $("tvFill").value;
  if (fill === "random") return { col: "area", label: "ln(area)", ln: true };
  if (SIGNED_FILLS.has(fill)) {
    const col = fill === "growth" ? GROWTH_COLUMN : fill;
    return { col, label: FILL_LABELS[fill] || col, ln: false };
  }
  // area is shown as ln(area) (the growth-relevant transform); other columns raw.
  if (fill === "area") return { col: "area", label: "ln(area)", ln: true };
  return { col: fill, label: FILL_LABELS[fill] || fill, ln: false };
}

function tvNumericOrNull(raw) {
  // A MISSING measurement is not zero. The server sends pandas NA as JSON null
  // (`_clean_value`), and `Number(null)` is 0, which `Number.isFinite` accepts
  // — so every unmeasured frame of a non-log metric became an observed
  // zero-valued point, pulling the curve, the y limits and the current-frame
  // interpolation toward it. Area's log branch discarded 0 and so happened to
  // be immune, which is why it went unnoticed. A real numeric zero
  // is a measurement and must survive.
  if (raw === null || raw === undefined) return null;
  if (typeof raw === "string" && raw.trim() === "") return null;
  if (typeof raw === "boolean") return null;
  const v = Number(raw);
  return Number.isFinite(v) ? v : null;
}

function tvTrackMetricPoints(metric) {
  // [{f, y}] sorted by frame for the selected track's metric column. A frame
  // with no measurement contributes no point, so the curve has a GAP there
  // rather than a fabricated value.
  const pts = [];
  for (const r of tv.trackHistory) {
    const f = tvNumericOrNull(r.frame);
    let v = tvNumericOrNull(r[metric.col]);
    if (f === null || v === null) continue;
    if (metric.ln) { if (v <= 0) continue; v = Math.log(v); }
    pts.push({ f, y: v });
  }
  pts.sort((p, q) => p.f - q.f);
  return pts;
}

function tvInterpY(pts, f) {
  if (f <= pts[0].f) return pts[0].y;
  const last = pts[pts.length - 1];
  if (f >= last.f) return last.y;
  for (let i = 1; i < pts.length; i++) {
    if (pts[i].f >= f) {
      const a = pts[i - 1], b = pts[i];
      const t = (f - a.f) / ((b.f - a.f) || 1);
      return a.y + (b.y - a.y) * t;
    }
  }
  return last.y;
}

function tvPlotColor() {
  // Match the cell fill palette exactly (same constants as the legend), for both
  // single-channel and composite datasets — the composite path used to return an
  // unrelated red for mCherry.
  const ch = tvIsOverlay() ? tvTrackChannel() : (tv.dataset ? tv.dataset.channel_base : "");
  if (tvLookup(tv.dataset && tv.dataset.channel_colours, ch)) return tvChannelTint(ch);
  return getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#6ea8fe";
}

// "Nice" evenly-spaced tick values in [lo, hi] (~count ticks), rounded to 1/2/5×10^n.
function tvNiceTicks(lo, hi, count) {
  const span = hi - lo;
  if (!(span > 0) || !Number.isFinite(span)) return [lo];
  const raw = span / Math.max(1, count);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const step = (norm >= 5 ? 5 : norm >= 2 ? 2 : 1) * mag;
  const ticks = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) ticks.push(v);
  return ticks;
}

// The focused track's metric against frame number, with a marker at the
// current plane whose halo pulses with `phase`.
function tvPlotTrack(phase = 0) {
  const plot = $("tvTrackPlot");
  const wrapWidth = Math.floor($("tvTrackPlotWrap").clientWidth);
  const wantWidth = Math.max(240, wrapWidth || plot.width);
  if (plot.width !== wantWidth) plot.width = wantWidth;  // resizing also clears it
  const g = plot.getContext("2d");
  const pw = plot.width;
  const ph = plot.height;
  g.clearRect(0, 0, pw, ph);
  const metric = tvPlotMetric();
  const points = tvTrackMetricPoints(metric);
  const caption = $("tvPlotLabel");
  if (caption) caption.textContent = `${metric.label} vs time`;
  if (points.length < 2) return;

  const rootStyle = getComputedStyle(document.documentElement);
  const tone = (name, fallback) => rootStyle.getPropertyValue(name).trim() || fallback;
  const dim = tone("--text-muted", "#8896aa");
  const ink = tone("--text", "#e7ecf3");
  const axis = tone("--border", "#2d3748");
  const rule = tone("--surface-3", "#252d3d");
  const stroke = tvPlotColor();

  const left = 50;
  const right = pw - 14;
  const top = 24;
  const bottom = ph - 36;
  const midX = (left + right) / 2;
  const fLo = points[0].f;
  const fHi = points[points.length - 1].f;
  let vLo = Math.min(...points.map(pt => pt.y));
  let vHi = Math.max(...points.map(pt => pt.y));
  if (vHi - vLo < 1e-6) { vLo -= 0.5; vHi += 0.5; }
  const toX = f => (fHi === fLo ? left : left + ((f - fLo) / (fHi - fLo)) * (right - left));
  const toY = v => bottom - ((v - vLo) / (vHi - vLo)) * (bottom - top);

  g.fillStyle = ink;
  g.font = "600 11px system-ui, sans-serif";
  g.textAlign = "center";
  g.textBaseline = "top";
  g.fillText(`Track ${tv.pickedTrack}` + (tvIsOverlay() ? ` · ${tvTrackChannel()}` : ""), midX, 4);

  g.font = "9px system-ui, sans-serif";
  g.lineWidth = 1;
  for (const v of tvNiceTicks(vLo, vHi, 4)) {
    const y = toY(v);
    g.strokeStyle = rule;
    g.beginPath();
    g.moveTo(left, y);
    g.lineTo(right, y);
    g.stroke();
    g.fillStyle = dim;
    g.textAlign = "right";
    g.textBaseline = "middle";
    g.fillText(v.toFixed(1), left - 5, y);
  }
  for (const f of tvNiceTicks(fLo, fHi, 5)) {
    const x = toX(f);
    g.strokeStyle = rule;
    g.beginPath();
    g.moveTo(x, top);
    g.lineTo(x, bottom);
    g.stroke();
    g.fillStyle = dim;
    g.textAlign = "center";
    g.textBaseline = "top";
    g.fillText(String(Math.round(f)), x, bottom + 5);
  }

  g.strokeStyle = axis;
  g.beginPath();
  g.moveTo(left, top);
  g.lineTo(left, bottom);
  g.lineTo(right, bottom);
  g.stroke();

  g.fillStyle = ink;
  g.textAlign = "center";
  g.textBaseline = "bottom";
  g.fillText("Frame", midX, ph - 2);
  g.save();
  g.translate(11, (top + bottom) / 2);
  g.rotate(-Math.PI / 2);
  g.textBaseline = "top";
  g.fillText(metric.label, 0, 0);
  g.restore();

  g.strokeStyle = stroke;
  g.lineWidth = 1.75;
  g.lineJoin = "round";
  g.beginPath();
  points.forEach((pt, i) => {
    if (i) g.lineTo(toX(pt.f), toY(pt.y));
    else g.moveTo(toX(pt.f), toY(pt.y));
  });
  g.stroke();

  const fNow = Math.min(fHi, Math.max(fLo, tvFrameNumberAt(tv.frame)));
  const cx = toX(fNow);
  const cy = toY(tvInterpY(points, fNow));
  g.setLineDash([3, 3]);
  g.globalAlpha = 0.4;
  g.beginPath();
  g.moveTo(cx, top);
  g.lineTo(cx, bottom);
  g.stroke();
  g.setLineDash([]);
  g.globalAlpha = 1;
  const halo = 3.5 + 1.5 * (0.5 + 0.5 * Math.sin(phase));
  g.fillStyle = stroke;
  g.globalAlpha = 0.25;
  g.beginPath();
  g.arc(cx, cy, halo + 3, 0, Math.PI * 2);
  g.fill();
  g.globalAlpha = 1;
  g.beginPath();
  g.arc(cx, cy, 3.5, 0, Math.PI * 2);
  g.fill();
  g.strokeStyle = "#fff";
  g.lineWidth = 1;
  g.stroke();
}


function tvPlotActive() {
  return Boolean(tv.pickedTrack) && tvTrackMetricPoints(tvPlotMetric()).length >= 2;
}

function tvRenderTrackPlot() {
  const active = tvPlotActive();
  $("tvTrackPlotWrap").style.display = active ? "" : "none";
  if (active) { tvPlotTrack(performance.now() / 300); tvPlotPulseStart(); }
  else tvPlotPulseStop();
}

function tvPlotPulseStart() {
  if (tv.plotRaf) return;
  const step = () => {
    if (!tvPlotActive() || !tvSectionVisible()) { tv.plotRaf = null; return; }
    tvPlotTrack(performance.now() / 300);
    tv.plotRaf = requestAnimationFrame(step);
  };
  tv.plotRaf = requestAnimationFrame(step);
}

function tvPlotPulseStop() {
  if (tv.plotRaf) { cancelAnimationFrame(tv.plotRaf); tv.plotRaf = null; }
}

function tvSectionVisible() {
  const sec = document.getElementById("section-tracking-viewer");
  return Boolean(sec && sec.offsetParent !== null);
}

/* ── wiring ──────────────────────────────────────────────────────────────────── */

// Listeners only: the first scan waits for the first visit to the tab (or a
// cross-link from the cladogram).
export function initTrackingViewer() {
  const reportFailure = err => tvSay(err.message, "error");

  $("tvPos").addEventListener("change", () => tvCascade.updateChannels());
  $("tvChannel").addEventListener("change", () => tvCascade.updateSplits());
  $("tvSplit").addEventListener("change", () => tvCascade.resolve());

  $("tvPlay").addEventListener("click", () => tvTogglePlay());
  $("tvFps").addEventListener("change", () => {
    tv.fps = Number($("tvFps").value) || 15;
    if (tv.playing) { tvStopPlay(); tvStartPlay(); }
  });
  $("tvSlider").addEventListener("input", () => tvGoTo($("tvSlider").value));
  $("tvFrameNum").addEventListener("change", () => tvGoTo($("tvFrameNum").value));
  $("tvPrev").addEventListener("click", () => tvGoTo(tv.frame - 1));
  $("tvNext").addEventListener("click", () => tvGoTo(tv.frame + 1));

  $("tvZoom").addEventListener("input", () => tvApplyZoom($("tvZoom").value));
  $("tvZoomOut").addEventListener("click", () => tvApplyZoom(tv.zoom - 0.25));
  $("tvZoomIn").addEventListener("click", () => tvApplyZoom(tv.zoom + 0.25));
  $("tvZoomReset").addEventListener("click", () => tvApplyZoom(1.75));

  for (const id of ["tvFill", "tvShowImg", "tvBorders", "tvDaughters", "tvLineage", "tvCentroids"]) {
    $(id).addEventListener("change", () => tvOnRenderOptionChange());
  }
  $("tvAlpha").addEventListener("input", () => tvOnRenderOptionChange());

  $("tvTrackId").addEventListener("change", () => {
    const typed = parseInt($("tvTrackId").value, 10);
    const id = Number.isFinite(typed) && typed > 0 ? typed : null;
    tvFocusTrack(id, tvTrackChannel()).catch(reportFailure);
  });
  $("tvClearTrack").addEventListener("click", () => tvFocusTrack(null).catch(reportFailure));
  $("tvJumpDivision").addEventListener("click", () => {
    const plane = tvDivisionFrame();
    if (plane === null) return;
    // Daughters are what a division shows; switched on without a change event.
    if (!$("tvDaughters").checked) $("tvDaughters").checked = true;
    tvGoTo(plane);
  });
  $("tvLineagePanel").addEventListener("click", (event) => {
    const chip = event.target.closest(".tv-chip");
    if (!chip) return;
    const id = parseInt(chip.dataset.tid, 10);
    if (!Number.isFinite(id) || id <= 0) return;
    tvStopPlay();
    tvFocusTrack(id, tvTrackChannel()).then(() => {
      // Bring the new track on screen when the current plane is outside it.
      const first = tvNavIndex("first_index");
      const last = tvNavIndex("last_index");
      if (first !== null && (tv.frame < first || (last !== null && tv.frame > last))) tvGoTo(first);
    }).catch(reportFailure);
  });

  $("tvLegendBtn").addEventListener("click", (event) => {
    event.stopPropagation();
    tvToggleLegend();
  });
  document.addEventListener("click", (event) => {
    if ($("tvLegend").hidden) return;
    if (!event.target.closest || !event.target.closest(".tv-fill-group")) tvToggleLegend(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("tvLegend").hidden) tvToggleLegend(false);
  });

  $("tvScan").addEventListener("click", () => {
    tvStopPlay();
    tv.booted = false;
    tvLaunch();
  });
  $("tvReload").addEventListener("click", () => tvReloadFrame());
  tvPlaneCanvas.addEventListener("click", event => tvPickAt(event).catch(reportFailure));
  window.addEventListener("resize", () => tvPaint());

  document.querySelectorAll(".nav-item").forEach((item) => {
    item.addEventListener("click", () => {
      if (item.dataset.section !== "tracking-viewer") { tvStopPlay(); tvPlotPulseStop(); }
    });
  });
  const tab = document.querySelector('[data-section="tracking-viewer"]');
  if (tab) {
    tab.addEventListener("click", () => {
      if (!tv.booted) tvLaunch();
      else if (tvPlotActive()) tvPlotPulseStart();
    });
  }
}

