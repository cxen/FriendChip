/* tiff-import.js — the Bio2TIFF page's "Import TIFFs" form.
 *
 * Two steps, as `friendchip import-tiffs` on the command line: Preview shows how
 * the names are read and writes nothing; Import writes exactly that mapping. The
 * mapping, its checks and their words come from the server, which runs the
 * command's own functions. These boxes are not settings: nothing here autosaves.
 * File names are data, so every row is built from nodes, never markup.
 */

import { $, api, log, flushSave } from './utils.js';
import { state } from './state.js';

// The mapping on screen, as the server sent it, while it still answers the form:
// any edit clears it, and Import is offered for nothing else.
let _previewed = null;
let _busy = false;
// Names typed per channel as the file names spell it, kept while the table is redrawn.
const _names = new Map();

const _BOXES = ["tiffImportFolder", "tiffImportPattern", "tiffImportPixelSize", "tiffImportInterval", "tiffImportLeaveOut"];

/** Which of the two buttons can be pressed now. Bio2TIFF's run controls call it too. */
export function updateTiffImportControls() {
  const preview = $("tiffImportPreview");
  const run = $("tiffImportRun");
  if (preview) preview.disabled = _busy;
  if (run) {
    run.disabled = _busy || !_previewed || _previewed.problems.length > 0
      || state.bio2tiffRunState === "running";
  }
}

function _body() {
  return {
    folder: $("tiffImportFolder").value.trim(),
    pattern: $("tiffImportPattern").value.trim(),
    channels: Object.fromEntries(_names),
    leaveOut: $("tiffImportLeaveOut").value.trim(),
    pixelSizeUm: $("tiffImportPixelSize").value.trim(),
    intervalMin: $("tiffImportInterval").value.trim(),
  };
}

function _say(status, error = "") {
  $("tiffImportStatus").textContent = status;
  $("tiffImportError").textContent = error;
}

function _edited() {
  const had = _previewed;
  _previewed = null;
  if (had) _say("Changed since the preview. Preview the mapping again before importing.");
  updateTiffImportControls();
}

function _cells(tag, texts) {
  const tr = document.createElement("tr");
  for (const text of texts) {
    const cell = document.createElement(tag);
    cell.textContent = text;
    tr.appendChild(cell);
  }
  return tr;
}

function _list(id, texts) {
  $(id).replaceChildren(...texts.map(text => {
    const li = document.createElement("li");
    li.textContent = text;
    return li;
  }));
}

function _frames(runs) {
  const spans = runs.map(([a, b]) => (a === b ? `${a}` : `${a}-${b}`));
  return spans.slice(0, 3).join(", ") + (spans.length > 3 ? " …" : "");
}

// One box per channel of the file names. Grey text is the name it has when left
// blank (declared before, the sample sheet's, or phase contrast).
function _renderChannels(rows) {
  const stored = new Map();
  for (const row of rows) if (!stored.has(row.channel_in_names)) stored.set(row.channel_in_names, row.channel);
  $("tiffImportChannelPart").style.display = stored.size ? "" : "none";
  $("tiffImportChannelRows").replaceChildren(...[...stored].map(([raw, name]) => {
    const tr = _cells("td", [raw || "(not in the names)"]);
    const cell = document.createElement("td");
    const input = document.createElement("input");
    input.type = "text";
    input.value = _names.get(raw) || "";
    input.placeholder = name || "Type a name";
    input.setAttribute("aria-label", `Name of ${raw}`);
    input.addEventListener("input", () => {
      if (input.value.trim()) _names.set(raw, input.value.trim());
      else _names.delete(raw);
    });
    cell.appendChild(input);
    tr.appendChild(cell);
    return tr;
  }));
}

function _renderMapping(mapping) {
  const said = [`${mapping.files} TIFF(s) read as ${mapping.pattern}`];
  if (mapping.frame_rule) said.push(`Frame numbers: ${mapping.frame_rule}`);
  if (mapping.pixel_size_um) said.push(`Pixel size: ${mapping.pixel_size_um} µm (${mapping.pixel_size_source})`);
  if (mapping.interval_min) said.push(`Frame interval: ${mapping.interval_min} min (${mapping.interval_source})`);
  $("tiffImportSummary").textContent = said.join(" · ");
  _list("tiffImportProblems", mapping.problems);
  _list("tiffImportNotes", mapping.notes);
  $("tiffImportRows").replaceChildren(...mapping.mapping.map(row => _cells("td", [
    row.position + (row.position_in_names ? ` (${row.position_in_names})` : ""),
    `${row.channel || "?"} (${row.channel_in_names})`,
    _frames(row.frames), String(row.images), row.first_file,
  ])));
  // Problems and no row: there is no channel to name, so the boxes typed in stay.
  if (mapping.mapping.length) _renderChannels(mapping.mapping);
  $("tiffImportMapping").style.display = "";
}

// What the command prints when no pattern was given: some names, and the patterns
// that fit all of them, each a button that fills the box.
function _renderSuggestions(data) {
  const box = $("tiffImportSuggestions");
  const examples = data.examples || [];
  const patterns = data.patterns || [];
  box.replaceChildren();
  box.style.display = examples.length ? "" : "none";
  if (!examples.length) return;
  const heading = document.createElement("div");
  heading.className = "hint";
  heading.textContent = `${data.files} TIFF(s), for example:`;
  const names = document.createElement("ul");
  names.className = "tiff-import-names";
  for (const name of examples) {
    const li = document.createElement("li");
    li.textContent = name;
    names.appendChild(li);
  }
  box.append(heading, names);
  if (!patterns.length) return;
  const fits = document.createElement("div");
  fits.className = "hint";
  fits.textContent = "These patterns fit every name. Pick the one that reads them right:";
  const buttons = document.createElement("div");
  buttons.className = "bar";
  for (const pattern of patterns) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = pattern;
    btn.onclick = () => {
      $("tiffImportPattern").value = pattern;
      return previewTiffImport();
    };
    buttons.appendChild(btn);
  }
  box.append(fits, buttons);
}

async function _post(endpoint, body) {
  _busy = true;
  updateTiffImportControls();
  try {
    const res = await api(endpoint, { method: "POST", body });
    let data = {};
    try { data = await res.json(); } catch (_) {}
    if (!res.ok && !data.error) data.error = data.message || res.statusText || "The server did not answer.";
    return { ok: res.ok, data };
  } catch (err) {
    return { ok: false, data: { error: String(err) } };
  } finally {
    _busy = false;
    updateTiffImportControls();
  }
}

// An answer belongs to the form it was asked for: one edited, or another
// experiment opened, while the folder was read is dropped.
const _asked = () => JSON.stringify([state.currentConfig?.paths?.source_directory || "", _body()]);

export async function previewTiffImport() {
  _previewed = null;
  _say("Reading the file names…");
  // A channel named in the table below just before counts here too.
  await flushSave("channels");
  const asked = _asked();
  const { data } = await _post("/api/bio2tiff/import/preview", _body());
  if (asked !== _asked()) {
    _say("Changed while the folder was read. Preview the mapping again.");
    return;
  }
  $("tiffImportMapping").style.display = "none";
  _renderSuggestions(data);
  if (!data.preview) { _say("", data.error); return; }
  _previewed = data.preview;
  _renderMapping(data.preview);
  updateTiffImportControls();
  _say(data.preview.problems.length
    ? "Nothing was written. Settle the lines in red, then preview again."
    : "Nothing was written yet. Check the mapping, then import.");
}

/** Write the previewed mapping and start the export. `onImported` repaints the page. */
async function _importTiffs(onImported) {
  if (!_previewed) return;
  // The page's waiting edits first, as the export itself does: saved after the
  // import, the old ranges would overwrite the new ones.
  for (const key of ["experiment", "channels", "acquisition", "bio2tiff"]) await flushSave(key);
  const body = { ..._body(), previewed: _previewed };
  _say("Importing…");
  const { data } = await _post("/api/bio2tiff/import", body);
  _previewed = null;
  if (data.config) {
    _names.clear();
    await onImported();
    $("tiffImportMapping").style.display = "none";
    $("tiffImportChannelPart").style.display = "none";
    _say(data.error ? "" : `${data.message} The export is running: see its progress below.`, data.error);
  } else {
    if (data.preview) { _renderMapping(data.preview); if (!data.preview.problems.length) _previewed = data.preview; }
    _say("", data.error);
  }
  updateTiffImportControls();
  log(data.error || data.message);
}

/** Another experiment was opened: this form described the last one. */
export function forgetTiffImport() {
  _previewed = null;
  _names.clear();
  for (const id of _BOXES) { const el = $(id); if (el) el.value = ""; }
  for (const id of ["tiffImportMapping", "tiffImportChannelPart", "tiffImportSuggestions"]) {
    const el = $(id);
    if (el) el.style.display = "none";
  }
  if ($("tiffImportStatus")) _say("");
  updateTiffImportControls();
}

export function initTiffImport(onImported) {
  $("tiffImportFields").addEventListener("input", _edited);
  $("tiffImportPreview").onclick = previewTiffImport;
  $("tiffImportRun").onclick = () => _importTiffs(onImported);
  updateTiffImportControls();
}
