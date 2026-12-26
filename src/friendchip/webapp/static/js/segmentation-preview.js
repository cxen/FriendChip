/* segmentation-preview.js — one frame through Omnipose at the settings on the page.
 *
 * Made by the segmentation stage's own code in a process of its own (the sidecar), so
 * the masks shown are the ones a run would save. The preview saves nothing. Its masks,
 * or the saved ones beside them, open in the editor (segmentation-editor.js), and the
 * corrections saved there are listed here. */

import { $, api, asTyped, askFirst, configSourceKey, fillSelect } from './utils.js';
import { closeEditor, initSegEditor, openCorrection } from './segmentation-editor.js';
import { forgetTraining, initSegTraining, trainingFollows } from './segmentation-training.js';
import { state } from './state.js';

let _asked = 0;     // an answer to an earlier question, or another experiment's, is dropped
let _shown = null;  // the frame previewed: what it was asked with, its labels
let _listed = null; // the experiment whose corrections are listed

function _say(text) { $("segPreviewStatus").textContent = text; }

/** Offer the positions and channels ticked on the page, keeping the picked ones. */
export function fillSegPreview(positions, channels) {
  for (const [id, values] of [["segPreviewPosition", positions], ["segPreviewChannel", channels]]) {
    const sel = $(id);
    if (!sel) continue;
    const picked = sel.value;
    fillSelect(sel, values);
    if (values.includes(picked)) sel.value = picked;
  }
  _span();
  const experiment = configSourceKey(state.currentConfig);
  if (experiment && experiment !== _listed) {
    _listed = experiment;
    _list();
  }
}

/** Drop the pictures when another experiment is opened: they are of the last one. */
export function forgetSegPreview() {
  _asked += 1;
  _shown = null;
  closeEditor();
  _drawList([], []);
  forgetTraining();
  $("segPreviewPanels").style.display = "none";
  $("segPreviewLegend").style.display = "none";
  $("segPreviewRun").disabled = false;
  $("segPreviewFrame").value = "";
  delete $("segPreviewFrame").dataset.of;
  _say("");
}

/** The frame box takes the frames that a run reads of the picked channel, and no other. */
async function _span() {
  const box = $("segPreviewFrame");
  const picked = { position: $("segPreviewPosition").value, channel: $("segPreviewChannel").value };
  const key = `${configSourceKey(state.currentConfig)}/${picked.position}/${picked.channel}`;
  if (!picked.position || !picked.channel || key === box.dataset.of) return;
  box.dataset.of = key;
  box.removeAttribute("max");
  box.min = "0";
  try {
    const res = await api("/api/segmentation/frames", { method: "POST", body: picked });
    if (!res.ok || box.dataset.of !== key) return;
    const { first, last } = await res.json();
    box.min = first;
    box.max = last;
    box.title = `Frames ${first} to ${last}`;
    if (box.value !== "") box.value = Math.min(Math.max(Number(box.value), first), last);
  } catch (err) {
    console.warn("[friendchip] the frames of the channel could not be asked", err);
  }
}

const _cells = n => `${n} ${n === 1 ? "cell" : "cells"}`;

function _show(data) {
  $("segPreviewImage").src = data.image;
  const out = data.edgeCells ? `, ${data.edgeCells} more at the rim left out` : "";
  $("segPreviewCaption").textContent = `Preview: ${_cells(data.cells)}${out}`;
  $("segPreviewLegend").style.display = data.rim ? "" : "none";
  const saved = data.savedImage;
  $("segPreviewSavedCard").style.display = saved ? "" : "none";
  if (saved) {
    $("segPreviewSavedImage").src = saved;
    $("segPreviewSavedCaption").textContent = `Saved mask: ${_cells(data.savedCells)}`;
  }
  $("segPreviewPanels").style.display = "";
  const beside = !saved ? "No saved mask of this frame to compare with."
    : data.identical ? "The saved mask is the same, pixel for pixel."
    : "The saved mask differs.";
  _say([`Frame ${data.frame}.`, beside, ...data.notes].join(" "));
}

async function _preview(settings) {
  const asked = ++_asked;
  const run = $("segPreviewRun");
  run.disabled = true;
  _say("Segmenting… The first preview also starts Omnipose, which takes longer.");
  const frame = {
    position: $("segPreviewPosition").value,
    channel: $("segPreviewChannel").value,
    frame: asTyped($("segPreviewFrame").value),
    settings,
  };
  try {
    const res = await api("/api/segmentation/preview", { method: "POST", body: frame });
    const data = await res.json();
    if (asked !== _asked) return;
    if (res.ok) {
      _shown = { frame: { ...frame, frame: data.frame, digest: data.digest }, labels: data.labels };
      _show(data);
    } else _say(data.error || `The preview failed (${res.status}).`);
  } catch (err) {
    if (asked === _asked) _say(`The preview failed: ${err}`);
  }
  if (asked === _asked) run.disabled = false;
}

/* ── corrections ── */

const _title = c => `${c.position} ${c.channel}, frame ${c.frame}`;

/** Open the editor from `button`; a refusal is said in `status`. */
async function _correct(button, status, frame, start, labels) {
  button.disabled = true;
  try {
    const why = await openCorrection(frame, start, labels);
    if (why) status.textContent = why;
  } catch (err) {
    status.textContent = `The frame could not be opened: ${err}`;
  } finally {
    button.disabled = false;
  }
}

async function _delete(correction) {
  const status = $("segCorrectionsStatus");
  if (!await askFirst(`Delete the saved correction of ${_title(correction)}? It cannot be made again by a run.`, "Delete")) return;
  const { position, channel, frame } = correction;
  try {
    const res = await api("/api/segmentation/correction/delete", { method: "POST", body: { position, channel, frame } });
    const data = await res.json();
    status.textContent = res.ok ? `Deleted the correction of ${_title(correction)}.` : data.error;
  } catch (err) {
    status.textContent = `The correction could not be deleted: ${err}`;
  }
  _list();
}

function _drawList(corrections, unreadable) {
  const status = $("segCorrectionsStatus");
  if (unreadable.length) status.textContent = `Not readable as a correction: ${unreadable.join(", ")}.`;
  $("segCorrectionsEmpty").style.display = corrections.length ? "none" : "";
  $("segCorrections").replaceChildren(...corrections.map(correction => {
    const row = document.createElement("li");
    const text = document.createElement("span");
    text.textContent = `${_title(correction)}: ${_cells(correction.cells)}`;
    const button = (label, act) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = label;
      b.setAttribute("aria-label", `${label} the correction of ${_title(correction)}`);
      b.addEventListener("click", () => act(b));
      return b;
    };
    const { position, channel, frame } = correction;
    row.append(text,
      button("Edit", b => _correct(b, status, { position, channel, frame, settings: {} }, "correction")),
      button("Delete", () => _delete(correction)));
    return row;
  }));
}

async function _list() {
  const experiment = _listed;
  try {
    const res = await api("/api/segmentation/corrections");
    if (!res.ok || experiment !== _listed) return;
    const data = await res.json();
    _drawList(data.corrections, data.unreadable);
    trainingFollows(data.corrections, data.minCorrections);
  } catch (err) {
    console.warn("[friendchip] the saved corrections could not be listed", err);
  }
}

/** Wire the panel; `settings` returns the page's settings as a save would send them. */
export function initSegPreview(settings) {
  const field = $("segPreviewField");
  // Its own boxes are no settings: a change in one must not reach the page's autosave.
  for (const type of ["input", "change"]) field.addEventListener(type, evt => evt.stopPropagation());
  for (const id of ["segPreviewPosition", "segPreviewChannel"]) $(id).addEventListener("change", _span);
  $("segPreviewRun").addEventListener("click", () => _preview(settings()));
  for (const [id, start] of [["segPreviewCorrect", "preview"], ["segPreviewSavedCorrect", "saved"]]) {
    $(id).addEventListener("click", evt => _correct(evt.currentTarget, $("segPreviewStatus"), _shown.frame, start, _shown.labels));
  }
  initSegEditor(_list);
  initSegTraining(settings);
}
