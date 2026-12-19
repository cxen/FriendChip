/* crop.js — Crop/stabilisation canvas tool */

import { api, debounce, elsewhereNote, flushSave, token } from './utils.js';
import { state } from './state.js';
import { refreshCropProgress } from './setup.js';

let cropPositions = [];
let cropState = {};
let cropCurrentIdx = 0;
let cropActive = "crop";
let cropDragState = null;
let cropDraftRect = null;
// Cache-buster for preview images. Stable across position navigation so the
// browser can reuse a previously-fetched image (important over SMB, where the
// underlying TIFF read is the slow part); refreshed only when the positions list
// is reloaded — the point at which the source TIFFs may actually have changed
// (e.g. a bio2tiff re-export). Mirrors the Tracking Viewer's per-session bust
// token; the old per-request `Date.now()` defeated browser caching entirely.
let cropBustToken = Date.now();
// The URL the canvas image was last loaded from. A chamber shows its image, so
// two chambers share one URL, and setting `src` to the value it already holds
// need not fire `onload` again: loadCropPosition draws at once when it matches.
let cropImageUrl = "";
// The alignment grid drawn over the image while turning it.
let cropShowGrid = false;

const canvas = document.getElementById("canvas");
const ctx = canvas.getContext("2d");
const cropImage = new Image();
const cropColors = { crop: "#ff7c00", stabilization: "#00d4ff" };
const cropFills = { crop: "rgba(255,124,0,0.20)", stabilization: "rgba(0,212,255,0.20)" };
const HANDLE_R = 7;

/** Forget everything about the PREVIOUS experiment.
 *
 * `cropState` is keyed by position NAME only, and two experiments routinely share
 * `Pos01`. Switching source directories therefore carried A's rectangles — and
 * A's `saved: true` — into B, and `loadCropPosition` was suppressed while the
 * active name was unchanged and `cropImage.src` was non-empty, so the canvas went
 * on showing A's image. An explicit Save, or a render-triggered autosave, then
 * POSTed those coordinates against B's config. Called from
 * `setConfig` when the source directory changes.
 */
export function forgetCropState() {
  finishWarned = false;
  cropState = {};
  cropPositions = [];
  cropCurrentIdx = 0;
  cropBustToken = Date.now();
  cropImageUrl = "";
  if (cropImage) cropImage.src = "";
}

/** What the page calls a position: `PosNN-kk` for chamber k of image PosNN, else
 * its name. The server's label; `name` is what a save sends. */
function shownName(pos) { return pos ? (pos.label || pos.name) : ""; }

/** The other chambers cut from the same image as `pos`, or [] for a plain one. */
function siblingChambers(pos) {
  if (!pos || pos.chamber == null) return [];
  return cropPositions.filter(p => p.chamber != null && p.source === pos.source && p.name !== pos.name);
}

/** The sibling chamber whose crop `crop` overlaps, or null. The save refuses
 * the overlap (cells there would be counted in both chambers); checking it here
 * too keeps the page from autosaving into that refusal on every redraw. */
function overlappedSibling(pos, crop) {
  if (!crop) return null;
  return siblingChambers(pos).find(p => rectsOverlap(crop, cropState[p.name]?.rects?.crop)) || null;
}

// The one-shot behind Finish Cropping: the first press over pending
// proposals warns and stays; the second goes on. Any edit, save or new Seed/Import
// puts the warning back (setCropRect, markCropProposed, a save's 200).
let finishWarned = false;

/** THE one way to change a rectangle — it also marks the position unsaved.
 *
 * `autosaveCurrentCropPosition` returns immediately when `saved` is true, and
 * every ordinary edit path (coordinate input, click placement, detect,
 * resize/move, arrow nudge, clear) assigned `cropState[…].rects[…]` directly
 * without clearing it. So adjusting an already-saved pair and navigating away
 * wrote NOTHING, while the badge still said Saved and a reload brought back the
 * older rectangles; only clear/import/seed happened to reset the flag by hand
 *. Routing every mutation through here is what stops the next edit
 * path being added without it.
 */
function setCropRect(pos, kind, rect) {
  if (!pos) return;
  ensureCropState(pos);
  cropState[pos.name].rects[kind] = rect;
  cropState[pos.name].saved = false;
  // A person's edit accepts a proposal: it is theirs now and may autosave.
  cropState[pos.name].proposed = false;
  finishWarned = false;
}

/** Mark a position's rects as a PROPOSAL (Seed/Import): unsaved, and exempt from
 * autosave until a person edits them (setCropRect clears it) or presses Save.
 * Call AFTER the setCropRect calls, which clear the flag. */
function markCropProposed(pos) {
  ensureCropState(pos);
  cropState[pos.name].saved = false;
  cropState[pos.name].proposed = true;
  finishWarned = false;
}

export async function refreshCropPositions({ dropProposals = false, select = "" } = {}) {
  const res = await api("/api/crop/positions");
  const data = await res.json();
  cropBustToken = Date.now();  // positions reloaded → allow a fresh image fetch
  const currentName = cropPositions[cropCurrentIdx]?.name || "";
  const previousState = cropState;
  cropPositions = data.positions || [];
  cropState = {};
  cropPositions.forEach(pos => {
    const previous = previousState[pos.name] || {};
    const previousRects = previous.rects || {};
    const serverPair = !!(pos.croppingRect && pos.stabilizationRect);
    // Work not on disk outlives this rebuild (the export-finished event reloads
    // positions): a Seed/Import proposal, and a hand edit autosave has not
    // sent yet, which goes out on the autosave this rebuild's redraw schedules. A saved
    // pair must not win over either; only Finish gives up a proposal over
    // one.
    const proposed = !!previous.proposed && !(dropProposals && serverPair);
    const unsavedEdit = previous.saved === false && !previous.proposed
      && !!(previousRects.crop || previousRects.stabilization);
    const local = proposed || unsavedEdit;
    const rect = (server, mine) => (local ? mine || server : server || mine) || null;
    cropState[pos.name] = {
      rects: {
        crop: rect(pos.croppingRect, previousRects.crop),
        stabilization: rect(pos.stabilizationRect, previousRects.stabilization),
      },
      saved: local ? false : serverPair || !!previous.saved,
      proposed,
    };
  });
  // `select`: the position to show after an add or a remove of a chamber.
  const wanted = select || currentName;
  if (wanted) {
    const idx = cropPositions.findIndex(pos => pos.name === wanted);
    cropCurrentIdx = idx >= 0 ? idx : 0;
  } else {
    cropCurrentIdx = 0;
  }
  renderCropBadges();
  if (cropPositions.length) {
    const activeName = cropPositions[cropCurrentIdx]?.name || "";
    if (!currentName || currentName !== activeName || !cropImage.src) {
      loadCropPosition(cropCurrentIdx);
    } else {
      updateCropPanel();
      drawCropCanvas();
    }
  } else {
    updateCropPanel();
  }
}

function currentCropPosition() { return cropPositions[cropCurrentIdx] || null; }
function currentRects() {
  const pos = currentCropPosition();
  return pos ? cropState[pos.name]?.rects || { crop: null, stabilization: null } : { crop: null, stabilization: null };
}
function ensureCropState(pos) {
  if (!cropState[pos.name]) cropState[pos.name] = { rects: { crop: null, stabilization: null }, saved: false, proposed: false };
}
function clamp(value, low, high) { return Math.max(low, Math.min(high, value)); }

function canvasPoint(evt) {
  const box = canvas.getBoundingClientRect();
  return {
    x: clamp(Math.round((evt.clientX - box.left) * canvas.width / box.width), 0, canvas.width),
    y: clamp(Math.round((evt.clientY - box.top) * canvas.height / box.height), 0, canvas.height),
  };
}
function normalizeRect(a, b) {
  const x0 = Math.min(a.x, b.x), x1 = Math.max(a.x, b.x);
  const y0 = Math.min(a.y, b.y), y1 = Math.max(a.y, b.y);
  return (x1 - x0 >= 5 && y1 - y0 >= 5) ? [x0, y0, x1, y1] : null;
}
function rectsOverlap(a, b) {
  if (!a || !b) return false;
  return a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1];
}
function rectHandles(r) {
  if (!r) return [];
  const [x0, y0, x1, y1] = r;
  const mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
  return [
    { id: "tl", x: x0, y: y0 }, { id: "tc", x: mx, y: y0 }, { id: "tr", x: x1, y: y0 },
    { id: "ml", x: x0, y: my }, { id: "mr", x: x1, y: my },
    { id: "bl", x: x0, y: y1 }, { id: "bc", x: mx, y: y1 }, { id: "br", x: x1, y: y1 },
  ];
}
const handleCursors = { tl: "nwse-resize", tc: "ns-resize", tr: "nesw-resize", ml: "ew-resize", mr: "ew-resize", bl: "nesw-resize", bc: "ns-resize", br: "nwse-resize" };

function hitHandle(pt, rect) {
  if (!rect) return null;
  const scale = canvas.width / canvas.getBoundingClientRect().width;
  const radius = HANDLE_R * scale;
  for (const handle of rectHandles(rect)) {
    const dx = pt.x - handle.x, dy = pt.y - handle.y;
    if (dx * dx + dy * dy <= radius * radius) return handle.id;
  }
  return null;
}
function insideRect(pt, rect) {
  return !!rect && pt.x >= rect[0] && pt.x <= rect[2] && pt.y >= rect[1] && pt.y <= rect[3];
}
function applyHandleDrag(orig, handle, dx, dy) {
  let [x0, y0, x1, y1] = orig;
  if (handle.includes("l")) x0 = clamp(x0 + dx, 0, x1 - 5);
  if (handle.includes("r")) x1 = clamp(x1 + dx, x0 + 5, canvas.width);
  if (handle.includes("t")) y0 = clamp(y0 + dy, 0, y1 - 5);
  if (handle.includes("b")) y1 = clamp(y1 + dy, y0 + 5, canvas.height);
  return [x0, y0, x1, y1];
}
function applyMove(orig, dx, dy) {
  const width = orig[2] - orig[0], height = orig[3] - orig[1];
  const x0 = clamp(orig[0] + dx, 0, canvas.width - width);
  const y0 = clamp(orig[1] + dy, 0, canvas.height - height);
  return [x0, y0, x0 + width, y0 + height];
}

const coordFields = {
  crop: { x0: "cropX0", y0: "cropY0", x1: "cropX1", y1: "cropY1" },
  stabilization: { x0: "stabX0", y0: "stabY0", x1: "stabX1", y1: "stabY1" },
};
function coordsAreBeingEdited(kind) {
  // Is the caret in one of THIS rectangle's four coordinate boxes?
  const active = document.activeElement;
  return !!active && Object.values(coordFields[kind])
    .some(id => document.getElementById(id) === active);
}

function coordDraftIsPartial(kind) {
  // Some boxes filled and some empty: a rectangle being typed, not an absent one.
  const vals = Object.values(coordFields[kind])
    .map(id => (document.getElementById(id).value || "").trim());
  return vals.some(v => v !== "") && vals.some(v => v === "");
}

function syncInputs(kind, rect) {
  // A validated rectangle always writes itself into the boxes. An ABSENT one
  // used to blank all four, and `onCoordInput` runs on every individual field's
  // change/Enter — so typing x0 and tabbing to y0 saw three missing values,
  // produced a null rect, and cleared x0 along with the rest. The four
  // coordinates could not be filled in incrementally, which is the only
  // keyboard route to creating a rectangle: the canvas has no keyboard
  // creation path and arrow nudging only moves an existing one.
  // The form DRAFT is therefore kept distinct from the validated state: a
  // partial draft is left visible until it is complete or explicitly cleared.
  if (!rect && (coordsAreBeingEdited(kind) || coordDraftIsPartial(kind))) return;
  ["x0", "y0", "x1", "y1"].forEach((key, idx) => {
    document.getElementById(coordFields[kind][key]).value = rect ? rect[idx] : "";
  });
}
function rectFromInputs(kind) {
  const vals = ["x0", "y0", "x1", "y1"].map(key => parseInt(document.getElementById(coordFields[kind][key]).value, 10));
  if (vals.some(v => Number.isNaN(v))) return null;
  const left = clamp(Math.min(vals[0], vals[2]), 0, canvas.width || 99999);
  const right = clamp(Math.max(vals[0], vals[2]), 0, canvas.width || 99999);
  const top = clamp(Math.min(vals[1], vals[3]), 0, canvas.height || 99999);
  const bottom = clamp(Math.max(vals[1], vals[3]), 0, canvas.height || 99999);
  return right - left >= 5 && bottom - top >= 5 ? [left, top, right, bottom] : null;
}
function onCoordInput(kind) {
  const pos = currentCropPosition();
  if (!pos) return;
  ensureCropState(pos);
  setCropRect(pos, kind, rectFromInputs(kind));
  updateCropPanel();
  drawCropCanvas();
}

function updateCropPreviews(rects) {
  [["previewCrop", rects.crop], ["previewStab", rects.stabilization]].forEach(([id, rect]) => {
    const preview = document.getElementById(id);
    const previewCtx = preview.getContext("2d");
    if (rect && cropImage.complete && cropImage.naturalWidth) {
      const [x0, y0, x1, y1] = rect;
      preview.width = x1 - x0; preview.height = y1 - y0;
      previewCtx.drawImage(cropImage, x0, y0, x1 - x0, y1 - y0, 0, 0, x1 - x0, y1 - y0);
    } else {
      preview.width = 10; preview.height = 10;
      previewCtx.clearRect(0, 0, 10, 10);
    }
  });
}

function renderCropBadges() {
  const box = document.getElementById("cropBadgeList");
  box.innerHTML = "";
  cropPositions.forEach((pos, idx) => {
    const badge = document.createElement("button");
    badge.className = "pos-badge" + (cropState[pos.name]?.saved ? " saved" : "") + (idx === cropCurrentIdx ? " current" : "");
    const dot = document.createElement("span");
    dot.className = "dot";
    badge.appendChild(dot);
    badge.appendChild(document.createTextNode(shownName(pos)));
    badge.onclick = async () => { await loadCropPosition(idx); renderCropBadges(); };
    box.appendChild(badge);
  });
}

/** One button per chamber of the current image, the current one active, so
 * another chamber's rectangles are one click away (they share the image). Hidden
 * on a plain image. */
function renderChamberSwitch(pos) {
  const box = document.getElementById("cropChamberSwitch");
  box.innerHTML = "";
  const chambers = pos && pos.chamber != null
    ? cropPositions.filter(p => p.chamber != null && p.source === pos.source)
    : [];
  box.style.display = chambers.length ? "" : "none";
  for (const chamber of chambers) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = shownName(chamber);
    btn.classList.toggle("active", chamber.name === pos.name);
    btn.setAttribute("aria-pressed", String(chamber.name === pos.name));
    btn.onclick = () => goToCropPosition(chamber.name);
    box.appendChild(btn);
  }
}

/** Show the position called `name` (a sibling chamber, from the switcher or a
 * click inside its dashed crop). */
async function goToCropPosition(name) {
  const idx = cropPositions.findIndex(p => p.name === name);
  if (idx < 0 || idx === cropCurrentIdx) return;
  await loadCropPosition(idx);
  renderCropBadges();
}

function updateCropPanel() {
  const pos = currentCropPosition();
  renderChamberSwitch(pos);
  const rects = currentRects();
  document.querySelectorAll("[data-crop-mode]").forEach(btn =>
    btn.classList.toggle("active", btn.dataset.cropMode === cropActive));
  syncInputs("crop", rects.crop);
  syncInputs("stabilization", rects.stabilization);
  syncRotationInputs(pos);
  updateCropPreviews(rects);
  renderCropBadges();
  const overlap = rectsOverlap(rects.crop, rects.stabilization);
  const sibling = overlappedSibling(pos, rects.crop);
  const saveOk = !!(pos && rects.crop && rects.stabilization && !overlap && !sibling);
  document.getElementById("saveCrop").disabled = !saveOk;
  document.getElementById("cropPositionLabel").textContent = pos ? `${cropCurrentIdx + 1} / ${cropPositions.length}` : "";
  document.getElementById("cropSubtitle").textContent = !pos ? ""
    : pos.chamber != null
      ? `${shownName(pos)}: chamber ${pos.chamber} of ${pos.source} (${pos.imageName || ""})`
      : `${pos.name} ${pos.imageName || ""}`;
  document.getElementById("addCropChamber").disabled = !pos;
  document.getElementById("removeCropChamber").disabled = !pos || pos.chamber == null;
  document.getElementById("cropPrev").disabled = cropCurrentIdx === 0;
  document.getElementById("cropNext").disabled = cropCurrentIdx >= cropPositions.length - 1;
  const status = document.getElementById("cropStatus");
  if (!pos) status.textContent = elsewhereNote()
    || (state.bio2tiffReady ? "No TIFF positions found." : "Bio2TIFF outputs are required first.");
  else if (overlap) status.textContent = "Crop and stabilisation rectangles must not overlap.";
  else if (sibling) status.textContent = `The crop of ${shownName(pos)} overlaps the crop of ${shownName(sibling)}: cells there would be counted in both chambers.`;
  else if (cropState[pos.name]?.proposed) status.textContent = `${shownName(pos)} — proposed, not saved: check it, then Save & Continue (or adjust it)`;
  else if (saveOk && !cropState[pos.name]?.saved) status.textContent = `${shownName(pos)} — saving…`;
  else status.textContent = cropState[pos.name]?.saved ? `Saved ${shownName(pos)}` : shownName(pos);
  // A complete, valid pair persists on its own; the button stays for saving and
  // advancing in one press.
  if (saveOk) scheduleCropAutosave();
}

function drawHandle(x, y, color) {
  const scale = canvas.width / canvas.getBoundingClientRect().width;
  const radius = HANDLE_R * scale;
  ctx.save();
  ctx.fillStyle = "#fff";
  ctx.strokeStyle = color;
  ctx.lineWidth = Math.max(1.5, scale);
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.fill(); ctx.stroke();
  ctx.restore();
}
function drawRect(rect, kind, dashed = false) {
  if (!rect) return;
  const [x0, y0, x1, y1] = rect;
  const width = Math.max(2, Math.round(Math.min(canvas.width, canvas.height) / 500));
  ctx.save();
  ctx.fillStyle = cropFills[kind];
  ctx.strokeStyle = cropColors[kind];
  ctx.lineWidth = width;
  if (dashed) ctx.setLineDash([width * 3, width * 2]);
  ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
  ctx.strokeRect(x0, y0, x1 - x0, y1 - y0);
  ctx.restore();
  if (!dashed) rectHandles(rect).forEach(h => drawHandle(h.x, h.y, cropColors[kind]));
}
function drawRectLabel(rect, text) {
  const size = Math.max(14, Math.round(Math.min(canvas.width, canvas.height) / 40));
  ctx.save();
  ctx.font = `600 ${size}px sans-serif`;
  ctx.textBaseline = "top";
  const pad = size / 3;
  const w = ctx.measureText(text).width + 2 * pad;
  ctx.fillStyle = "rgba(0, 0, 0, 0.55)";
  ctx.fillRect(rect[0], rect[1], w, size + 2 * pad);
  ctx.fillStyle = cropColors.crop;
  ctx.fillText(text, rect[0] + pad, rect[1] + pad);
  ctx.restore();
}
function drawCropCanvas() {
  if (!cropImage.complete || !cropImage.naturalWidth) return;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(cropImage, 0, 0);
  // The image's other chambers, dashed and labelled: where this one's crop must
  // not go. A click inside one switches to it (canvas pointerdown).
  siblingChambers(currentCropPosition()).forEach(p => {
    const rect = cropState[p.name]?.rects?.crop;
    drawRect(rect, "crop", true);
    if (rect) drawRectLabel(rect, shownName(p));
  });
  if (cropShowGrid) drawAlignmentGrid();
  const rects = currentRects();
  const other = cropActive === "crop" ? "stabilization" : "crop";
  drawRect(rects[other], other);
  drawRect(rects[cropActive], cropActive);
  if (cropDraftRect) drawRect(cropDraftRect, cropActive, true);
}
/** Thin axis-aligned lines to straighten a chip against. */
function drawAlignmentGrid() {
  const step = Math.max(32, Math.round(Math.min(canvas.width, canvas.height) / 16));
  ctx.save();
  ctx.strokeStyle = "rgba(255, 255, 255, 0.35)";
  ctx.lineWidth = Math.max(1, Math.round(Math.min(canvas.width, canvas.height) / 1000));
  ctx.beginPath();
  for (let x = step; x < canvas.width; x += step) { ctx.moveTo(x + 0.5, 0); ctx.lineTo(x + 0.5, canvas.height); }
  for (let y = step; y < canvas.height; y += step) { ctx.moveTo(0, y + 0.5); ctx.lineTo(canvas.width, y + 0.5); }
  ctx.stroke();
  ctx.restore();
}

function updateCursor(pt) {
  const rects = currentRects();
  const activeHandle = hitHandle(pt, rects[cropActive]);
  if (activeHandle) { canvas.style.cursor = handleCursors[activeHandle]; return; }
  if (insideRect(pt, rects[cropActive])) { canvas.style.cursor = "move"; return; }
  const other = cropActive === "crop" ? "stabilization" : "crop";
  if (hitHandle(pt, rects[other])) { canvas.style.cursor = handleCursors[hitHandle(pt, rects[other])]; return; }
  if (insideRect(pt, rects[other])) { canvas.style.cursor = "move"; return; }
  canvas.style.cursor = "crosshair";
}

// Persist the position being left before showing another one.
//
// Rectangles drawn on the canvas live ONLY in `cropState` until something POSTs
// them. Navigation used to do nothing, so drawing a pair and pressing Next threw
// it away — silently, because `refreshCropPositions` rebuilds `cropState` from
// the server on the next load and the browser copy simply vanishes. Every other
// section of the webapp has auto-saved since 2026-07-24; this panel was the one
// place where doing the work and moving on lost it, and the work here (a
// hand-placed ROI per position) is the least regenerable in the whole app.
//
// Only a COMPLETE, non-overlapping pair is sent — the same test `saveCurrentCropPosition`
// applies — so a half-drawn position is left alone rather than 400ing on [INV-06].
// Debounced, and called from `updateCropPanel` — the one function every path
// that settles a rectangle already ends in (drag, resize, coordinate entry,
// arrow nudge, click-to-seed). Hooking the render rather than each of those is
// what stops a sixth path being added later without a save. Mirrors
// `wireAutosave` in utils.js, which every other section uses.
export function scheduleCropAutosave() {
  debounce("crop-rects", () => { autosaveCurrentCropPosition(); }, 800);
}

async function autosaveCurrentCropPosition() {
  const pos = currentCropPosition();
  // A proposal needs a person's act (an edit or Save) to persist.
  if (!pos || cropState[pos.name]?.saved || cropState[pos.name]?.proposed) return;
  const rects = currentRects();
  if (!rects.crop || !rects.stabilization || rectsOverlap(rects.crop, rects.stabilization)) return;
  if (overlappedSibling(pos, rects.crop)) return;
  await saveCurrentCropPosition();
}

async function loadCropPosition(idx) {
  if (idx < 0 || idx >= cropPositions.length) return;
  await autosaveCurrentCropPosition();
  cropCurrentIdx = idx;
  cropActive = "crop";
  cropDraftRect = null; cropDragState = null;
  const pos = cropPositions[idx];
  cropImage.onload = () => {
    canvas.width = cropImage.naturalWidth;
    canvas.height = cropImage.naturalHeight;
    updateCropPanel(); drawCropCanvas();
  };
  cropImage.onerror = () => {
    document.getElementById("cropStatus").textContent = "Could not load image for " + shownName(pos);
  };
  // The turn rides the URL: the server reads it from the config, the
  // browser caches per turn, so a new angle is never shown the old picture.
  const url = pos.imageUrl + "?token=" + encodeURIComponent(token) + "&t=" + cropBustToken
    + "&rot=" + encodeURIComponent(pos.rotationDeg || 0);
  if (url === cropImageUrl && cropImage.complete && cropImage.naturalWidth) {
    // Another chamber of the image already shown: no new load, so no onload.
    drawCropCanvas();
  } else {
    cropImageUrl = url;
    cropImage.src = url;
  }
  updateCropPanel();
}

/* ── Click-to-assist ──────────────────────────────────────────────────────────
 * An empty click (no drag) seeds a ROI for the active mode: a stabilisation ROI
 * from server-side bright-blob detection near the click (the click disambiguates
 * the position label from the bright cell band), or a chamber-sized crop box
 * centred on the click. Drag still draws manually; the user fine-tunes either
 * with the handles/arrow keys afterward. */
function chamberBoxSizePx() {
  // 1. Replicate an existing crop rect's size — once the user sets one chamber,
  //    every other position's chamber is the same physical size.
  for (const name in cropState) {
    const c = cropState[name]?.rects?.crop;
    if (c) return { w: c[2] - c[0], h: c[3] - c[1] };
  }
  // 2. Derive from chamber geometry ÷ pixel size (µm → px).
  const cfg = state.currentConfig || {};
  let px = cfg.growth_analysis?.pixel_size_um;
  if (px && typeof px === "object") px = Object.values(px).find(v => typeof v === "number");
  const chW = cfg.chamber?.chamber_width_microns;
  const chD = cfg.chamber?.chamber_depth_microns;
  if (px > 0 && chW > 0) return { w: Math.round(chW / px), h: Math.round((chD || chW) / px) };
  // 3. Fallback: ~45% of the frame, square.
  const s = Math.round(Math.min(canvas.width, canvas.height) * 0.45);
  return { w: s, h: s };
}

function placeCropBoxAt(pt, pos) {
  const size = chamberBoxSizePx();
  const w = Math.min(size.w, canvas.width);
  const h = Math.min(size.h, canvas.height);
  const x0 = clamp(pt.x - Math.round(w / 2), 0, canvas.width - w);
  const y0 = clamp(pt.y - Math.round(h / 2), 0, canvas.height - h);
  ensureCropState(pos);
  setCropRect(pos, "crop", [x0, y0, x0 + w, y0 + h]);
  cropActive = "crop";
  updateCropPanel();
  drawCropCanvas();
}

async function detectStabAt(pt, pos) {
  document.getElementById("cropStatus").textContent = "Detecting stabilisation ROI…";
  try {
    const res = await api("/api/crop/detect", { method: "POST", body: { name: pos.name, x: pt.x, y: pt.y } });
    const data = await res.json();
    if (data.rect) {
      ensureCropState(pos);
      setCropRect(pos, "stabilization", data.rect);
      cropActive = "stabilization";
    } else {
      document.getElementById("cropStatus").textContent = data.message || "No bright feature near the click";
    }
  } catch (err) {
    document.getElementById("cropStatus").textContent = "Detection failed: " + err;
  }
  updateCropPanel();
  drawCropCanvas();
}

// Seed every not-yet-drawn position from the ones already drawn by hand. The
// server returns PROPOSALS and saves nothing: they land in the unsaved client
// state, so the user steps through them with Prev/Next and presses Save on each.
// The rects are the one thing an experiment cannot regenerate, and the measured
// error has no usable per-position confidence score — so review is the feature,
// not a caveat. See friendchip/roi_template.py.
// The outcome of a seed or an import goes to #cropOutcome, never #cropStatus:
// updateCropPanel() rewrites #cropStatus on every redraw (and autosave redraws it
// again), which erased the message and the skipped list at once.
// It is cleared only when the next seed or import starts.
async function seedRemainingCropPositions() {
  const status = document.getElementById("cropOutcome");
  status.textContent = "Seeding from the positions you have drawn…";
  try {
    const res = await api("/api/crop/seed", { method: "POST", body: {} });
    const data = await res.json();
    (data.proposals || []).forEach((proposal) => {
      const pos = cropPositions.find((p) => p.name === proposal.name);
      if (!pos) return;
      ensureCropState(pos);
      setCropRect(pos, "crop", proposal.crop);
      setCropRect(pos, "stabilization", proposal.stabilization);
      markCropProposed(pos);   // unsaved, and stays so until a person edits or saves it
    });
    const skipped = (data.skipped || []).length;
    status.textContent = (data.message || "") + (skipped ? ` ${skipped} skipped.` : "");
  } catch (err) {
    status.textContent = "Seeding failed: " + err;
  }
  updateCropPanel();
  drawCropCanvas();
  // The line sits at the foot of a tall side panel, below the fold on a normal
  // window: bring it into view so the result is actually seen.
  status.scrollIntoView({ block: "nearest" });
}

async function importCropRects() {
  const status = document.getElementById("cropOutcome");
  const path = (document.getElementById("cropImportPath")?.value || "").trim();
  if (!path) { status.textContent = "Enter the path of a file holding the rectangles."; status.scrollIntoView({ block: "nearest" }); return; }
  status.textContent = "Importing rectangles…";
  try {
    const res = await api("/api/crop/import", { method: "POST", body: { path } });
    const data = await res.json();
    if (!res.ok) { status.textContent = "Import failed: " + (data.error || res.status); status.scrollIntoView({ block: "nearest" }); return; }
    (data.proposals || []).forEach((proposal) => {
      const pos = cropPositions.find((p) => p.name === proposal.name);
      if (!pos) return;
      ensureCropState(pos);
      setCropRect(pos, "crop", proposal.crop);
      setCropRect(pos, "stabilization", proposal.stabilization);
      markCropProposed(pos);   // imported, not yet looked at → unsaved, not autosaved
    });
    const skipped = data.skipped || [];
    const detail = skipped.length
      ? ` ${skipped.length} skipped: ` + skipped.map((s) => `${s.name} (${s.reason})`).join(", ")
      : "";
    status.textContent = (data.message || "") + detail;
  } catch (err) {
    status.textContent = "Import failed: " + err;
  }
  updateCropPanel();
  drawCropCanvas();
  // The line sits at the foot of a tall side panel, below the fold on a normal
  // window: bring it into view so the result is actually seen.
  status.scrollIntoView({ block: "nearest" });
}

/** Whether a position holds a pair the save accepts. */
function pairIsSavable(pos) {
  const rects = cropState[pos?.name]?.rects;
  return !!(rects?.crop && rects.stabilization) && !rectsOverlap(rects.crop, rects.stabilization)
    && !overlappedSibling(pos, rects.crop);
}

/** Give every chamber of `pos`'s image that has no stabilisation rectangle the one
 * `pos` holds, on the page: the chambers of one image share the strip, whichever
 * was drawn first, the strip or the chambers. Never replaces one.
 * Returns the chambers it filled. */
function shareStabilisation(pos) {
  const strip = cropState[pos?.name]?.rects?.stabilization;
  if (!strip) return [];
  return siblingChambers(pos).filter(p => {
    if (cropState[p.name]?.rects?.stabilization) return false;
    setCropRect(p, "stabilization", [...strip]);
    return true;
  });
}

async function saveCurrentCropPosition() {
  const pos = currentCropPosition();
  if (!pos) return false;
  if (!pairIsSavable(pos)) { updateCropPanel(); return false; }
  if (!await saveCropPair(pos)) return false;
  // A chamber whose crop was drawn before any strip is complete now: saved here,
  // since the autosave only ever sends the position on screen.
  const also = [];
  for (const chamber of shareStabilisation(pos)) {
    if (!pairIsSavable(chamber)) continue;
    if (!await saveCropPair(chamber)) return false;
    also.push(shownName(chamber));
  }
  if (also.length) {
    document.getElementById("cropStatus").textContent =
      `Saved ${shownName(pos)}, and ${also.join(", ")} with the same stabilisation rectangle`;
  }
  return true;
}

async function saveCropPair(pos) {
  const rects = cropState[pos.name].rects;
  const res = await api("/api/crop/save", { method: "POST", body: { name: pos.name, crop: rects.crop, stabilization: rects.stabilization, frame: pos.imageFrame ?? null } });
  if (res.ok) {
    // The answer carries the saved config: merged as the Crop
    // page's own save, so this page is left as it is and the others follow.
    const data = await res.json().catch(() => ({}));
    if (data.config) state.mergeConfig?.(data.config, "crop");
    cropState[pos.name].saved = true;
    cropState[pos.name].proposed = false;
    pos.croppingRect = rects.crop;
    pos.stabilizationRect = rects.stabilization;
    finishWarned = false;
    document.getElementById("cropStatus").textContent = `Saved ${shownName(pos)}`;
    // autoSwitch=false: saving must never navigate. Saving the LAST position
    // flips cropReady false→true, and with autoSwitch the progress refresh then
    // jumped to Pipeline Settings — which is exactly when the user is reviewing
    // that position, so the seeded ROI they were about to fine-tune was pulled
    // off screen. The rects are the one thing an experiment cannot regenerate,
    // so leaving the tab is the user's decision: `finishCrop` is the only door.
    await refreshCropProgress();
    return true;
  }
  document.getElementById("cropStatus").textContent = await res.text();
  return false;
}

/* ── Rotation ───────────────────────────────────────────────────────
 * One angle per exported image (its chambers share it), saved on its own
 * endpoint a moment after the last change. The server turns the picture with
 * the stages' own turn, so a rect drawn on it lands on the pixels they read. */
const ROTATION_LIMIT = 10;

function syncRotationInputs(pos) {
  const value = String(pos?.rotationDeg || 0);
  for (const id of ["cropRotation", "cropRotationSlider"]) {
    const el = document.getElementById(id);
    if (document.activeElement !== el) el.value = value;
    el.disabled = !pos;
  }
  document.getElementById("cropRotationAll").disabled = !pos;
}

function rotationInputValue(id) {
  const raw = Number(document.getElementById(id).value);
  if (!Number.isFinite(raw)) return null;
  return Math.round(clamp(raw, -ROTATION_LIMIT, ROTATION_LIMIT) * 100) / 100;
}

function mirrorRotationInput(id) {
  const value = rotationInputValue(id);
  if (value === null) return;
  const twin = id === "cropRotation" ? "cropRotationSlider" : "cropRotation";
  document.getElementById(twin).value = String(value);
}

function onRotationInput(id) {
  const pos = currentCropPosition();
  const value = rotationInputValue(id);
  if (!pos || value === null) return;
  const twin = id === "cropRotation" ? "cropRotationSlider" : "cropRotation";
  document.getElementById(twin).value = String(value);
  debounce("crop-rotation", () => { saveRotation(pos, value, false); }, 300);
}

async function saveRotation(pos, value, all) {
  const res = await api("/api/crop/rotation", {
    method: "POST", body: { image: pos.source, rotation_deg: value, all },
  });
  if (!res.ok) { rotationOutcome(await res.text()); syncRotationInputs(currentCropPosition()); return; }
  const data = await res.json().catch(() => ({}));
  if (data.config) state.mergeConfig?.(data.config, "crop");
  // Reload from the server: the turn is in each position's entry, and a
  // stabilisation strip the turn pulled in off the corners must replace the
  // page's copy, or the next autosave would send the old one back. Unsaved
  // proposals and edits survive the reload (refreshCropPositions).
  await refreshCropPositions();
  // The picture's URL carries the turn, so this loads the turned image.
  if (cropPositions.length) await loadCropPosition(cropCurrentIdx);
  rotationOutcome(data.message || "");
}

/** A turn's outcome, on its own line under the rotation controls: in view
 * where the person is working, so the page never scrolls to show it. It used to
 * share #cropOutcome at the foot of the side panel and scroll there on every
 * change of the slider. */
function rotationOutcome(text) {
  document.getElementById("cropRotationOutcome").textContent = text;
}

async function applyRotationToAll() {
  const pos = currentCropPosition();
  const value = rotationInputValue("cropRotation");
  if (!pos || value === null) return;
  await saveRotation(pos, value, true);
}

/* ── Chambers ──────────────────────────────────────────────────────────────────
 * Several chambers on one image: each is a position of its own, numbered by the
 * server (chamber k of PosNN is the position PosNN-kk). The
 * first Add chamber on a plain image makes two, the first keeping the image's
 * saved rectangles; removing down to one chamber makes the image one position
 * again. Both write through the server; the page then reloads the list. */
function chamberOutcome(text) {
  // Under the chamber buttons, so it is in view without scrolling: at the foot
  // of the side panel it scrolled the page down on every press.
  document.getElementById("cropChamberOutcome").textContent = text;
}

async function addChamber() {
  const pos = currentCropPosition();
  if (!pos) return;
  const image = pos.source || pos.name;
  // A proposal is not accepted by cutting the image (only Save & Continue or an
  // edit accepts one), so it is refused here, never dropped.
  const onImage = cropPositions.filter(p => (p.source || p.name) === image);
  const proposed = onImage.find(p => cropState[p.name]?.proposed);
  if (proposed) {
    chamberOutcome(`${shownName(proposed)} holds a proposal that is not saved: Save & Continue or adjust it first, then Add chamber.`);
    return;
  }
  // One rectangle drawn without the other cannot be saved, so the server has not
  // got it: it goes to chamber 1 on the page, below. Not when the server
  // holds a pair one of whose rectangles was cleared here: the cut would bring the
  // cleared one back, so that is asked first.
  const held = pos.chamber == null ? cropState[pos.name] : null;
  const half = held && held.saved === false
    && !!held.rects.crop !== !!held.rects.stabilization ? { ...held.rects } : null;
  if (half && pos.croppingRect && pos.stabilizationRect) {
    chamberOutcome(`${shownName(pos)} has a saved pair with one rectangle cleared since: draw it again first, then Add chamber.`);
    return;
  }
  // A finished pair still waiting for its autosave goes out first, so the
  // first chamber takes what is on the screen.
  await flushSave("crop-rects");
  await autosaveCurrentCropPosition();
  try {
    const res = await api("/api/crop/chamber", { method: "POST", body: { image } });
    const data = await res.json();
    if (!res.ok) { chamberOutcome("Add chamber refused: " + (data.error || res.status)); return; }
    if (data.config) state.mergeConfig?.(data.config, "crop");
    await refreshCropPositions({ select: data.current });
    const added = (data.added || []).map(n => cropPositions.find(p => p.name === n)).filter(Boolean);
    let note = "";
    if (half && added.length > 1) {
      const first = added[0];
      cropState[first.name] = { rects: half, saved: false, proposed: false };
      shareStabilisation(first);
      note = ` The ${half.crop ? "crop" : "stabilisation rectangle"} of ${shownName(first)} is on this page only: `
        + `it is saved once its ${half.crop ? "stabilisation rectangle" : "crop"} is drawn.`;
    } else {
      // A later chamber takes a strip drawn on this page and not saved yet.
      const strip = added.length && siblingChambers(added[0]).find(p => cropState[p.name]?.rects?.stabilization);
      if (strip) shareStabilisation(strip);
    }
    updateCropPanel(); drawCropCanvas();
    await refreshCropProgress();
    chamberOutcome((data.message || "") + note);
  } catch (err) {
    chamberOutcome("Add chamber failed: " + err);
  }
}

async function removeChamber() {
  const pos = currentCropPosition();
  if (!pos || pos.chamber == null) return;
  const ask = globalThis.confirm;
  if (typeof ask === "function" && !ask(`Remove chamber ${shownName(pos)} (${pos.name}) and its rectangles?`)) return;
  await flushSave("crop-rects");
  try {
    const res = await api("/api/crop/chamber/remove", { method: "POST", body: { name: pos.name } });
    const data = await res.json();
    if (!res.ok) { chamberOutcome("Remove chamber refused: " + (data.error || res.status)); return; }
    // The save may rename or drop a chamber in positions.selected:
    // Pipeline Settings repaints from it, or its next save would undo that.
    if (data.config) state.mergeConfig?.(data.config, "crop");
    // The chamber folded back into its image takes what is drawn on this page and
    // not saved with it.
    const [folded, image] = Object.entries(data.renamed || {})[0] || [];
    const held = folded ? cropState[folded] : null;
    const unsaved = held && held.saved === false && !held.proposed
      && (held.rects.crop || held.rects.stabilization) ? { ...held.rects } : null;
    await refreshCropPositions({ select: data.current });
    if (unsaved && cropState[image]) {
      cropState[image] = { rects: unsaved, saved: false, proposed: false };
      updateCropPanel(); drawCropCanvas();
    }
    await refreshCropProgress();
    chamberOutcome(data.message || "");
  } catch (err) {
    chamberOutcome("Remove chamber failed: " + err);
  }
}

export function initCrop() {
  // The two mirror each other while moving; the turn is SAVED on release
  // (`change`), never per tick of a drag.
  for (const id of ["cropRotation", "cropRotationSlider"]) {
    document.getElementById(id).addEventListener("input", () => mirrorRotationInput(id));
    document.getElementById(id).addEventListener("change", () => onRotationInput(id));
  }
  document.getElementById("cropRotationAll").addEventListener("click", applyRotationToAll);
  document.getElementById("cropGridToggle").addEventListener("click", evt => {
    cropShowGrid = !cropShowGrid;
    evt.currentTarget.setAttribute("aria-pressed", String(cropShowGrid));
    evt.currentTarget.classList.toggle("active", cropShowGrid);
    drawCropCanvas();
  });
  for (const kind of ["crop", "stabilization"]) {
    for (const fieldId of Object.values(coordFields[kind])) {
      document.getElementById(fieldId).addEventListener("change", () => onCoordInput(kind));
      document.getElementById(fieldId).addEventListener("keydown", evt => { if (evt.key === "Enter") onCoordInput(kind); });
    }
  }

  canvas.addEventListener("pointerdown", evt => {
    const pos = currentCropPosition();
    if (!pos) return;
    evt.preventDefault();
    canvas.setPointerCapture(evt.pointerId);
    ensureCropState(pos);
    const pt = canvasPoint(evt);
    const rects = currentRects();
    let kind = cropActive, mode = "draw", handle = null;
    const activeHandle = hitHandle(pt, rects[cropActive]);
    if (activeHandle) { mode = "resize"; handle = activeHandle; }
    else if (insideRect(pt, rects[cropActive])) { mode = "move"; }
    else {
      const other = cropActive === "crop" ? "stabilization" : "crop";
      const otherHandle = hitHandle(pt, rects[other]);
      if (otherHandle) { kind = other; cropActive = other; mode = "resize"; handle = otherHandle; }
      else if (insideRect(pt, rects[other])) { kind = other; cropActive = other; mode = "move"; }
    }
    if (mode === "draw") {
      // Inside another chamber's crop a new crop could only overlap it: the click
      // means "edit that chamber".
      const sibling = siblingChambers(pos).find(p => insideRect(pt, cropState[p.name]?.rects?.crop));
      if (sibling) {
        canvas.releasePointerCapture(evt.pointerId);
        goToCropPosition(sibling.name);
        return;
      }
      cropDraftRect = [pt.x, pt.y, pt.x, pt.y];
      cropDragState = { mode, kind, startX: pt.x, startY: pt.y };
    } else {
      cropDragState = { mode, kind, handle, orig: [...rects[kind]], startX: pt.x, startY: pt.y };
    }
    updateCropPanel(); drawCropCanvas();
  });

  canvas.addEventListener("pointermove", evt => {
    const pt = canvasPoint(evt);
    if (!cropDragState) { updateCursor(pt); return; }
    const pos = currentCropPosition();
    if (!pos) return;
    const dx = pt.x - cropDragState.startX, dy = pt.y - cropDragState.startY;
    if (cropDragState.mode === "draw") {
      cropDraftRect = normalizeRect({ x: cropDragState.startX, y: cropDragState.startY }, pt);
      updateCropPreviews({ ...currentRects(), [cropDragState.kind]: cropDraftRect });
    } else if (cropDragState.mode === "resize") {
      setCropRect(pos, cropDragState.kind, applyHandleDrag(cropDragState.orig, cropDragState.handle, dx, dy));
      updateCropPanel();
    } else if (cropDragState.mode === "move") {
      setCropRect(pos, cropDragState.kind, applyMove(cropDragState.orig, dx, dy));
      updateCropPanel();
    }
    drawCropCanvas();
  });

  canvas.addEventListener("pointerup", evt => {
    if (!cropDragState) return;
    const pos = currentCropPosition();
    const pt = canvasPoint(evt);
    if (cropDragState.mode === "draw" && pos) {
      const finalRect = normalizeRect({ x: cropDragState.startX, y: cropDragState.startY }, pt);
      cropDraftRect = null;
      if (finalRect) {
        ensureCropState(pos);
        setCropRect(pos, cropDragState.kind, finalRect);
        if (cropDragState.kind === "crop" && !cropState[pos.name].rects.stabilization) cropActive = "stabilization";
      } else {
        // A click, not a drag → seed the active ROI from the click point.
        cropDragState = null;
        if (cropActive === "stabilization") detectStabAt(pt, pos);
        else placeCropBoxAt(pt, pos);
        return;
      }
    }
    cropDragState = null;
    updateCropPanel(); drawCropCanvas();
  });

  document.addEventListener("keydown", evt => {
    if (state.activeTab !== "crop") return;
    const arrows = ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"];
    if (!arrows.includes(evt.key)) return;
    // Not while the caret is in a text box. The handler checked only the active
    // TAB and that a rect exists, so an arrow key pressed while editing a
    // coordinate or the import path moved the ROI and had its default
    // prevented — losing ordinary caret movement and number-input stepping
    // inside the very fields this tab asks you to type in.
    const focused = document.activeElement;
    if (focused && (
      focused.isContentEditable
      || ["INPUT", "TEXTAREA", "SELECT"].includes(focused.tagName)
    )) return;
    const pos = currentCropPosition();
    if (!pos) return;
    const rects = currentRects();
    const rect = rects[cropActive];
    if (!rect) return;
    evt.preventDefault();
    const step = evt.shiftKey ? 10 : 1;
    const dx = evt.key === "ArrowLeft" ? -step : evt.key === "ArrowRight" ? step : 0;
    const dy = evt.key === "ArrowUp" ? -step : evt.key === "ArrowDown" ? step : 0;
    ensureCropState(pos);
    setCropRect(pos, cropActive, applyMove(rect, dx, dy));
    updateCropPanel(); drawCropCanvas();
  });

  document.querySelectorAll("[data-crop-mode]").forEach(btn => btn.addEventListener("click", () => {
    cropActive = btn.dataset.cropMode;
    updateCropPanel(); drawCropCanvas();
  }));

  document.getElementById("seedCropRects").onclick = seedRemainingCropPositions;
  document.getElementById("addCropChamber").onclick = addChamber;
  document.getElementById("removeCropChamber").onclick = removeChamber;
  document.getElementById("importCropRects").onclick = importCropRects;
  document.getElementById("cropImportPath")?.addEventListener("keydown", (evt) => { if (evt.key === "Enter") { evt.preventDefault(); importCropRects(); } });
  document.getElementById("clearCropRect").onclick = () => {
    const pos = currentCropPosition();
    if (!pos) return;
    ensureCropState(pos);
    setCropRect(pos, cropActive, null);
    cropState[pos.name].saved = false;
    updateCropPanel(); drawCropCanvas();
  };
  document.getElementById("cropPrev").onclick = async () => {
    await loadCropPosition(cropCurrentIdx - 1); renderCropBadges();
  };
  document.getElementById("cropNext").onclick = async () => {
    await loadCropPosition(cropCurrentIdx + 1); renderCropBadges();
  };

  document.getElementById("saveCrop").onclick = async () => {
    const ok = await saveCurrentCropPosition();
    if (ok && cropCurrentIdx < cropPositions.length - 1) await loadCropPosition(cropCurrentIdx + 1);
    renderCropBadges();
  };
  document.getElementById("finishCrop").onclick = async () => {
    const proposals = () => Object.values(cropState).filter((c) => c.proposed).length;
    // Ready with proposals pending means every pending one sits over a saved pair
    // (Import over positions already drawn). Moving on would drop them with no
    // word, so the first press says so and stays; the second keeps the saved
    // rectangles. Nothing is saved on either press.
    if (state.cropReady && proposals() && !finishWarned) {
      finishWarned = true;
      document.getElementById("cropStatus").textContent =
        `${proposals()} proposed position(s) not saved; the saved rectangles stay. ` +
        "Save & Continue each, or press Finish again to keep the saved ones.";
      return;
    }
    const rects = currentRects();
    const here = currentCropPosition();
    // Finish must not accept the proposal in view: only Save & Continue does.
    if (rects.crop && rects.stabilization && !cropState[here?.name]?.proposed) await saveCurrentCropPosition();
    // autoSwitch stays false here too — the explicit switch below is the single
    // door to Pipeline Settings, and two of them would be one to keep in sync.
    await refreshCropProgress();
    if (state.cropReady) {
      const dropped = proposals();
      if (dropped) {
        // Going on keeps the saved rectangles and drops the proposals, so the view
        // holds the saved values if the person comes back.
        await refreshCropPositions({ dropProposals: true });
        const outcome = document.getElementById("cropOutcome");
        if (outcome) outcome.textContent = `${dropped} proposed position(s) dropped; the saved rectangles were kept.`;
      }
      finishWarned = false;
      state.showTab?.("settings", true);
    } else {
      const pending = proposals();
      if (pending) {
        document.getElementById("cropStatus").textContent =
          `${pending} proposed position(s) not saved: check each, then Save & Continue.`;
      }
    }
  };
}
