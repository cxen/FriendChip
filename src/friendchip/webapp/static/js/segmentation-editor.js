/* segmentation-editor.js — correct one frame's masks by hand.
 *
 * Opened from the segmentation preview or from the list of saved corrections, in a
 * dialog over the page. A save writes one training pair and nothing else: the saved
 * masks, the settings and the stages' records stay as they are. The labels themselves
 * are changed in label-edit.js. */

import { $, api, askFirst } from './utils.js';
import { LabelEdit, decodeLabels, encodeLabels } from './label-edit.js';

const OUTLINE = "rgb(255, 200, 0)";      // the preview's amber
const PICKED = [0, 212, 255];
const RIM = "rgba(60, 140, 255, .45)";   // the preview's blue for what a run leaves out
const MIN_ZOOM = 0.1, MAX_ZOOM = 40;

const HINTS = {
  select: "Click a cell to select it. Delete removes the selected cell.",
  brush: "Drag to add to the selected cell. With none selected, start inside a cell to add to it, or on the background to draw a new one. The brush never paints over another cell.",
  erase: "Drag to erase. It erases any cell under it.",
  merge: "Click a cell, then each cell to join to it.",
  split: "Drag a line across a cell. Start and end it outside the cell.",
  link: "For a cell that touches itself and is drawn as parts: click a part, then the part that continues it. Click the pair again to unlink it. Parts that only touch stay unlinked.",
  pan: "Drag to move the picture.",
};
const KEYS = { v: "select", b: "brush", e: "erase", m: "merge", s: "split", l: "link", h: "pan" };

let _open = null;      // the correction being made, null while the dialog is closed
let _afterSave = null; // redraws the list of saved corrections
let _drawing = 0;

const canvas = () => $("segEditorCanvas");
const _say = text => { $("segEditorStatus").textContent = text; };
const _cells = n => `${n} ${n === 1 ? "cell" : "cells"}`;
const _pieces = n => `${n} loose ${n === 1 ? "piece" : "pieces"}`;

function _unsaved() { return !!_open && _open.edit.last !== _open.savedStep; }

/* ── opening and closing ── */

/** Open a frame. `frame` names it (position, channel, frame, settings, digest), `start`
 * is what to begin from, and `labels` are the preview's when it begins there. Returns
 * why it could not be opened, or "". */
export async function openCorrection(frame, start, labels = null) {
  const res = await api("/api/segmentation/correction/open", { method: "POST", body: { ...frame, start } });
  const data = await res.json();
  if (!res.ok) return data.error || `The frame could not be opened (${res.status}).`;
  const image = new Image();
  image.src = data.image;
  await image.decode();
  const { width, height } = data;
  _open = {
    frame: { ...frame, digest: data.digest }, start, image, replaces: data.saved,
    edit: new LabelEdit(decodeLabels(data.labels ?? labels), width, height, data.links, data.minPiece),
    savedStep: null, selected: 0, tool: "brush", stroke: null, held: false,
    zoom: 1, left: 0, top: 0, x: width >> 1, y: height >> 1, cross: false,
    outlines: null, tint: null, stale: true,
  };
  $("segEditorTitle").textContent = `Correct ${frame.position} ${frame.channel}, frame ${frame.frame}`;
  _open.rim = data.rim;
  $("segEditorRim").style.display = data.rim ? "" : "none";
  $("segEditorOutlines").checked = true;
  $("segEditorSave").disabled = false;
  $("segEditor").showModal();
  _pickTool("brush");
  _fit();
  _changed("");
  canvas().focus();
  return "";
}

async function _close() {
  _lift();
  if (_unsaved() && !await askFirst("Close without saving? Your changes to this frame are lost.", "Discard changes")) return;
  closeEditor();
}

/** Close at once, the changes with it: another experiment was opened. */
export function closeEditor() {
  _open = null;
  if ($("segEditor").open) $("segEditor").close();
}

async function _save(replaces = _open.replaces) {
  const at = _open, { edit } = at;
  const save = $("segEditorSave");
  if (save.disabled) return;
  _lift();
  save.disabled = true;
  _say("Saving…");
  const step = edit.last;
  let again = null;
  try {
    const res = await api("/api/segmentation/correction/save", {
      method: "POST",
      body: { ...at.frame, start: at.start, labels: encodeLabels(edit.labels), links: edit.links, replaces },
    });
    const data = await res.json().catch(() => ({}));
    if (at !== _open) return;
    if (res.ok) {
      at.replaces = data.saved;
      if (step === edit.last) {
        edit.take(decodeLabels(data.labels), data.links);
        at.savedStep = edit.last;
      }
      at.selected = 0;
      const said = [`Saved ${_cells(data.cells)} in ${data.folder}.`];
      if (data.piecesKept) said.push(`${_pieces(data.piecesKept)} became a cell of its own.`);
      if (data.piecesDropped) said.push(`${_pieces(data.piecesDropped)} under ${edit.minPiece} pixels removed.`);
      if (data.linksDropped) said.push("A link between parts that do not touch was removed.");
      _changed(said.join(" "));
      _afterSave?.();
    } else if (data.exists) {
      again = data;
    } else {
      _say(data.error || (res.status === 413 ? "The frame is too large to send. Nothing was saved."
        : `The save failed (${res.status}).`));
    }
  } catch (err) {
    if (at === _open) _say(`The save failed: ${err}`);
  } finally {
    if (at === _open) save.disabled = false;
  }
  if (!again) return;
  _say(`${again.error} Nothing was saved yet.`);
  if (await askFirst(`${again.error} Replace it with this one?`, "Replace") && at === _open) await _save(again.exists);
}

/* ── drawing ── */

/** After any change to the labels: outlines and counts are of the labels before it. */
function _changed(text) {
  const { edit } = _open;
  _open.stale = true;
  if (_open.selected && !edit.labels.includes(_open.selected)) _open.selected = 0;
  $("segEditorUndo").disabled = !edit.canUndo;
  $("segEditorRedo").disabled = !edit.canRedo;
  if (text !== undefined) _say(text);
  _redraw();
}

function _redraw() {
  $("segEditorDelete").disabled = !_open.selected;
  $("segEditorNew").disabled = !_open.selected;
  $("segEditorZoom").textContent = `${Math.round(100 * _open.zoom)}%`;
  _drawing ||= requestAnimationFrame(() => { _drawing = 0; if (_open) _draw(); });
}

/** The cells' outlines as one path, and the middle of each cell for the links. */
function _trace() {
  const { edit } = _open, { labels, width, height } = edit;
  const path = new Path2D(), sums = new Map();
  for (let y = 0; y <= height; y++) {
    for (let x = 0; x <= width; x++) {
      const here = edit.at(x, y);
      if (here !== edit.at(x - 1, y)) { path.moveTo(x, y); path.lineTo(x, y + 1); }
      if (here !== edit.at(x, y - 1)) { path.moveTo(x, y); path.lineTo(x + 1, y); }
    }
  }
  if (edit.links.length) {
    const linked = new Set(edit.links.flat());
    labels.forEach((label, i) => {
      if (!linked.has(label)) return;
      const sum = sums.get(label) || [0, 0, 0];
      sum[0] += i % width; sum[1] += Math.floor(i / width); sum[2] += 1;
      sums.set(label, sum);
    });
  }
  _open.outlines = path;
  _open.middles = new Map([...sums].map(([label, [x, y, n]]) => [label, [x / n + 0.5, y / n + 0.5]]));
}

function _tint() {
  const { edit, selected } = _open;
  const tint = _open.tint ||= Object.assign(document.createElement("canvas"), { width: edit.width, height: edit.height });
  const ctx = tint.getContext("2d");
  const pixels = ctx.createImageData(edit.width, edit.height);
  if (selected) edit.labels.forEach((label, i) => { if (label === selected) pixels.data.set([...PICKED, 110], 4 * i); });
  ctx.putImageData(pixels, 0, 0);
  _open.tinted = selected;
}

function _draw() {
  const c = canvas(), box = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  const w = Math.round(box.width * dpr), h = Math.round(box.height * dpr);
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  if (_open.stale) _trace();
  if (_open.stale || _open.tinted !== _open.selected) _tint();
  _open.stale = false;
  const { zoom, left, top, edit } = _open, ctx = c.getContext("2d"), px = 1 / zoom;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.setTransform(dpr * zoom, 0, 0, dpr * zoom, dpr * left, dpr * top);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(_open.image, 0, 0);
  ctx.drawImage(_open.tint, 0, 0);
  const rim = _open.rim;
  if (rim) {  // every run leaves out the cells that touch this band
    const { width: fw, height: fh } = _open.edit;
    ctx.fillStyle = RIM;
    ctx.fillRect(0, 0, fw, rim);
    ctx.fillRect(0, fh - rim, fw, rim);
    ctx.fillRect(0, rim, rim, fh - 2 * rim);
    ctx.fillRect(fw - rim, rim, rim, fh - 2 * rim);
  }
  if ($("segEditorOutlines").checked) {
    ctx.strokeStyle = OUTLINE;
    ctx.lineWidth = 1.5 * px;
    ctx.stroke(_open.outlines);
    ctx.strokeStyle = ctx.fillStyle = `rgb(${PICKED})`;
    ctx.lineWidth = 2 * px;
    for (const link of edit.links) {
      const ends = link.map(label => _open.middles.get(label));
      if (!ends[0] || !ends[1]) continue;
      ctx.beginPath(); ctx.moveTo(...ends[0]); ctx.lineTo(...ends[1]); ctx.stroke();
      for (const end of ends) { ctx.beginPath(); ctx.arc(...end, 3 * px, 0, 7); ctx.fill(); }
    }
  }
  ctx.strokeStyle = "#fff";
  ctx.lineWidth = 1.5 * px;
  const { stroke, tool, x, y } = _open;
  if (stroke && tool === "split") {
    ctx.beginPath(); ctx.moveTo(stroke.x + 0.5, stroke.y + 0.5); ctx.lineTo(x + 0.5, y + 0.5); ctx.stroke();
  } else if (tool === "brush" || tool === "erase") {
    ctx.beginPath(); ctx.arc(x + 0.5, y + 0.5, _radius() + 0.5, 0, 7); ctx.stroke();
  }
  if (_open.cross) {
    const arm = 9 * px;
    ctx.beginPath();
    ctx.moveTo(x + 0.5 - arm, y + 0.5); ctx.lineTo(x + 0.5 + arm, y + 0.5);
    ctx.moveTo(x + 0.5, y + 0.5 - arm); ctx.lineTo(x + 0.5, y + 0.5 + arm);
    ctx.stroke();
  }
}

/* ── the view ── */

function _fit() {
  const box = canvas().getBoundingClientRect(), { width, height } = _open.edit;
  _open.zoom = Math.min(MAX_ZOOM, box.width / width, box.height / height);
  _open.left = (box.width - width * _open.zoom) / 2;
  _open.top = (box.height - height * _open.zoom) / 2;
  _redraw();
}

/** Zoom by `factor` about a point of the canvas, its middle by default. */
function _zoomBy(factor, cx, cy) {
  const box = canvas().getBoundingClientRect();
  cx ??= box.width / 2; cy ??= box.height / 2;
  const zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, _open.zoom * factor));
  _open.left = cx - (cx - _open.left) * zoom / _open.zoom;
  _open.top = cy - (cy - _open.top) * zoom / _open.zoom;
  _open.zoom = zoom;
  _redraw();
}

/** Bring the keyboard's cross into view. */
function _follow() {
  const box = canvas().getBoundingClientRect(), edge = 20;
  const cx = _open.left + _open.x * _open.zoom, cy = _open.top + _open.y * _open.zoom;
  _open.left += Math.max(0, edge - cx) - Math.max(0, cx - box.width + edge);
  _open.top += Math.max(0, edge - cy) - Math.max(0, cy - box.height + edge);
}

/* ── the tools: the pointer and the keyboard both press, move and release here ── */

const _radius = () => Math.min(50, Math.max(0, Math.round(Number($("segEditorBrush").value) || 0)));

function _pickTool(tool) {
  _lift();
  _open.tool = tool;
  // These two begin with a click on the first cell, never with one selected before.
  if (tool === "merge" || tool === "link") _open.selected = 0;
  for (const b of document.querySelectorAll("[data-seg-tool]")) {
    const on = b.dataset.segTool === tool;
    b.classList.toggle("active", on);
    b.setAttribute("aria-pressed", String(on));
  }
  $("segEditorHint").textContent = HINTS[tool];
  _redraw();
}

function _press() {
  const { edit, tool, x, y, selected } = _open, here = edit.at(x, y);
  if (tool === "select") {
    _open.selected = here;
    _say(here ? "" : "No cell there.");
  } else if (tool === "merge" || tool === "link") {
    if (!selected || !here) _open.selected = here;
    else if (here !== selected && tool === "merge") {
      edit.merge(selected, here);
      _changed("Joined into one cell.");
    } else if (here !== selected) {
      if (!edit.touch(selected, here)) _say("These two do not touch, so a link between them means nothing.");
      else {
        const before = edit.links.length;
        edit.toggleLink(selected, here);
        _open.selected = here;
        _changed(edit.links.length > before ? "Linked as parts of one cell." : "Unlinked.");
      }
    }
  } else if (tool === "split") {
    _open.stroke = { x, y };
  } else {
    if (tool === "brush" && !selected) _open.selected = here || edit.freeLabel();
    if (tool === "brush" && !_open.selected) { _say("This frame holds as many cells as a mask can."); return; }
    edit.begin();
    _open.stroke = { x, y };
    _apply(x, y);
  }
  _redraw();
}

function _apply(x, y) {
  const { edit, stroke, tool, selected } = _open;
  if (tool === "brush") edit.paint(selected, stroke.x, stroke.y, x, y, _radius());
  else edit.erase(stroke.x, stroke.y, x, y, _radius());
  _open.stroke = { x, y };
  _open.stale = true;
}

function _move(x, y) {
  _open.x = x; _open.y = y;
  if (_open.stroke && _open.tool !== "split") _apply(x, y);
  _redraw();
}

function _release() {
  const { edit, stroke, tool, x, y } = _open;
  if (!stroke) return;
  _open.stroke = null;
  if (tool === "split") {
    const cut = edit.split(stroke.x, stroke.y, x, y);
    _changed(cut ? `Split ${_cells(cut)}.` : "The line crosses no cell from side to side.");
  } else {
    edit.commit();
    _changed("");
  }
}

/** End a stroke still down, one the keyboard began, before anything else is done: it
 * stays a step of its own. A split line not finished cuts nothing. */
function _lift() {
  if (_open.tool === "split") _open.stroke = null;
  _release();
}

function _newCell() {
  _pickTool("brush");
  _open.selected = 0;
  _redraw();
}

function _deleteSelected() {
  _lift();
  if (!_open.selected) return;
  _open.edit.remove(_open.selected);
  _changed("Cell deleted.");
}

function _step(back) {
  if (_open.stroke) return;
  if (back ? _open.edit.undo() : _open.edit.redo()) _changed(back ? "Undone." : "Redone.");
}

/* ── listening ── */

function _pixel(evt) {
  const box = canvas().getBoundingClientRect(), { zoom, left, top, edit } = _open;
  const within = (v, size) => Math.min(size - 1, Math.max(0, Math.floor(v)));
  return [within((evt.clientX - box.left - left) / zoom, edit.width),
    within((evt.clientY - box.top - top) / zoom, edit.height)];
}

function _onKey(evt) {
  if (!_open) return;
  if (evt.key === "Escape") { evt.preventDefault(); _close(); return; }
  const key = evt.key.toLowerCase();
  if (evt.ctrlKey || evt.metaKey) {
    if (key === "z") _step(!evt.shiftKey);
    else if (key === "y") _step(false);
    else if (key === "s") _save();
    else return;
    evt.preventDefault();
    return;
  }
  if (evt.altKey || evt.target.matches?.("input[type=number]")) return;
  const onCanvas = evt.target === canvas();
  const arrow = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[evt.key];
  if (onCanvas && arrow) {
    const by = evt.shiftKey ? 10 : 1, { width, height } = _open.edit;
    _open.cross = true;
    _move(Math.min(width - 1, Math.max(0, _open.x + by * arrow[0])),
      Math.min(height - 1, Math.max(0, _open.y + by * arrow[1])));
    _follow();
  } else if (onCanvas && evt.key === "Enter") {
    _open.cross = true;
    if (_open.stroke) _release(); else if (_open.tool !== "pan") _press();
  } else if (onCanvas && evt.key === " ") _open.held = true;
  else if (_open.stroke) return;
  else if (KEYS[key]) _pickTool(KEYS[key]);
  else if (key === "delete" || key === "backspace") _deleteSelected();
  else if (key === "n") _newCell();
  else if (key === "o") { $("segEditorOutlines").click(); }
  else if (key === "[" || key === "]") {
    $("segEditorBrush").value = Math.max(0, _radius() + (key === "]" ? 1 : -1));
    _redraw();
  }
  else if (key === "+" || key === "=") _zoomBy(1.25);
  else if (key === "-") _zoomBy(0.8);
  else if (key === "0") _fit();
  else return;
  evt.preventDefault();
}

/** Wire the dialog; `afterSave` is called when a correction was saved. */
export function initSegEditor(afterSave) {
  _afterSave = afterSave;
  const dialog = $("segEditor"), c = canvas();
  dialog.addEventListener("cancel", evt => { evt.preventDefault(); _close(); });
  dialog.addEventListener("keydown", _onKey);
  dialog.addEventListener("keyup", evt => { if (evt.key === " " && _open) _open.held = false; });
  for (const b of document.querySelectorAll("[data-seg-tool]")) {
    b.addEventListener("click", () => { _pickTool(b.dataset.segTool); c.focus(); });
  }
  $("segEditorNew").addEventListener("click", () => { _newCell(); c.focus(); });
  $("segEditorDelete").addEventListener("click", _deleteSelected);
  $("segEditorUndo").addEventListener("click", () => _step(true));
  $("segEditorRedo").addEventListener("click", () => _step(false));
  $("segEditorOutlines").addEventListener("change", _redraw);
  $("segEditorBrush").addEventListener("input", _redraw);
  $("segEditorZoomIn").addEventListener("click", () => _zoomBy(1.25));
  $("segEditorZoomOut").addEventListener("click", () => _zoomBy(0.8));
  $("segEditorFit").addEventListener("click", _fit);
  $("segEditorSave").addEventListener("click", () => _save());
  $("segEditorClose").addEventListener("click", _close);
  new ResizeObserver(() => { if (_open) _redraw(); }).observe(c);

  let panned = null;
  c.addEventListener("pointerdown", evt => {
    if (!_open || _open.stroke || evt.button > 1) return;
    evt.preventDefault();
    c.focus();
    c.setPointerCapture(evt.pointerId);
    _open.cross = false;
    if (evt.button === 1 || _open.held || _open.tool === "pan") { panned = [evt.clientX, evt.clientY]; return; }
    [_open.x, _open.y] = _pixel(evt);
    _press();
  });
  c.addEventListener("pointermove", evt => {
    if (!_open) return;
    if (panned) {
      _open.left += evt.clientX - panned[0]; _open.top += evt.clientY - panned[1];
      panned = [evt.clientX, evt.clientY];
      _redraw();
      return;
    }
    // A stroke in progress on the keyboard is not the pointer's to move.
    if (_open.cross && _open.stroke) return;
    _open.cross = false;
    _move(..._pixel(evt));
  });
  for (const type of ["pointerup", "pointercancel"]) {
    c.addEventListener(type, () => { if (panned) panned = null; else if (_open && !_open.cross) _release(); });
  }
  c.addEventListener("wheel", evt => {
    if (!_open) return;
    evt.preventDefault();
    const box = c.getBoundingClientRect();
    _zoomBy(Math.exp(-evt.deltaY / 400), evt.clientX - box.left, evt.clientY - box.top);
  }, { passive: false });
}
