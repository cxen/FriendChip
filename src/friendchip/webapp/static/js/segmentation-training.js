/* segmentation-training.js — train Omnipose further on the saved corrections.
 *
 * The training runs beside the webapp and takes minutes; this panel starts it, follows it
 * and lists the models it made, each beside the built-in network it started from. A model
 * is used only when its button puts its path in the model box above, which saves like any
 * other edit of that box. */

import { $, api, askFirst, optionEl, setMenu } from './utils.js';

const POLL_MS = 1500;
const ROLES = {
  phase: { name: "Phase", box: "segModelPhase" },
  fluorescence: { name: "Fluorescence", box: "segModelFluorescence" },
};
const DOING = {
  start: "Starting Omnipose…",
  read: "Reading the corrections…",
  train: "Training",
  calibrate: "Setting the edge of the cells",
  compare: "Comparing the trained model with the built-in one",
};
/* The rows about frames in a row: fewer is better in each. */
const STEADY = [
  ["lost", "Cells gone in the next frame"],
  ["new", "Cells that appear from nowhere"],
  ["merged", "Cells that merge with another"],
  ["jumped", "Cells that change size by over a quarter"],
  ["ragged", "Cells with a ragged outline"],
];

let _corrections = {};   // saved corrections of each role
let _needed = 2;
let _busy = false;
let _models = [];
let _timer = null;
let _asked = 0;     // an answer about another experiment is dropped
let _settings = null;

const _say = text => { $("segTrainingStatus").textContent = text; };
const _percent = value => value === null || value === undefined ? "–" : `${value.toFixed(1)}%`;
const _frames = n => `${n} ${n === 1 ? "frame" : "frames"}`;

/** Forget the last experiment's models and its training. */
export function forgetTraining() {
  _asked += 1;
  clearTimeout(_timer);
  _corrections = {};
  _draw({ state: "idle" }, []);
  _say("");
}

/** The corrections were listed again; a training needs `needed` of one role. */
export function trainingFollows(corrections, needed) {
  _corrections = {};
  for (const { role } of corrections) _corrections[role] = (_corrections[role] ?? 0) + 1;
  _needed = needed ?? _needed;
  _refresh();
}

/** The menu says how many corrections each role has; too few disable the start. */
function _offer() {
  const menu = $("segTrainingRole"), start = $("segTrainingStart");
  for (const option of menu.options) {
    const n = _corrections[option.value] ?? 0;
    option.textContent = `${ROLES[option.value].name} · ${n} ${n === 1 ? "correction" : "corrections"}`;
  }
  const short = (_corrections[menu.value] ?? 0) < _needed;
  start.disabled = _busy || short;
  start.title = short ? `Needs ${_needed} saved corrections of ${ROLES[menu.value].name}` : "";
}

async function _refresh() {
  clearTimeout(_timer);
  const asked = ++_asked;
  try {
    const res = await api("/api/segmentation/training");
    if (!res.ok || asked !== _asked) return;
    const { training, models } = await res.json();
    if (asked !== _asked) return;
    _draw(training, models);
    if (training.state === "running" || training.state === "elsewhere") _timer = setTimeout(_refresh, POLL_MS);
  } catch (err) {
    console.warn("[friendchip] the training could not be followed", err);
  }
}

function _draw(training, models) {
  const running = training.state === "running", elsewhere = training.state === "elsewhere";
  _busy = running || elsewhere;
  $("segTrainingRole").disabled = _busy;
  _offer();
  $("segTrainingStop").style.display = running || elsewhere ? "" : "none";
  const bar = $("segTrainingProgress");
  bar.style.display = running ? "" : "none";
  if (running) {
    if (training.of) { bar.max = training.of; bar.value = training.done; }
    else bar.removeAttribute("value");
    const far = training.of ? `: ${training.done} of ${training.of}` : "";
    _say(`${DOING[training.phase] ?? "Working"}${far}`);
  } else if (elsewhere) _say(`A model is being trained for ${training.folder}.`);
  else if (training.state === "failed") _say(`No model was made. ${training.error}`);
  else if (training.state === "stopped") _say("Stopped. Nothing was saved.");
  else if (training.state === "done") _say("Done. The new model is listed first.");
  _models = models;
  _menus();
  $("segModels").replaceChildren(...models.map(_model));
}

/** The model menus offer the models trained here, newest first, each for its role. */
function _menus() {
  for (const [role, { box }] of Object.entries(ROLES)) {
    const menu = $(box), group = menu.querySelector("optgroup[data-trained]");
    const picked = menu.value;
    const mine = _models.filter(m => m.role === role);
    group.replaceChildren(...mine.map(m => optionEl(m.path, m.path.split("/").pop())));
    group.hidden = !mine.length;
    setMenu(menu, picked, { exact: true });
  }
}

/** A model is used only on the channels ticked under Use these settings on: tick its own. */
function _applies(evt) {
  const model = _models.find(m => m.path === evt.target.value);
  if (!model) return;
  for (const tick of document.querySelectorAll("#segOmniChannels input[type=checkbox]")) {
    if (model.channels.includes(tick.value)) tick.checked = true;
  }
}

/** "more", "fewer" or "as many": the cells the trained model finds at the middle overlap. */
export function verdict({ held_out: { built_in, trained } }) {
  const [before, after] = [built_in.scores[1] ?? 0, trained.scores[1] ?? 0];
  return after > before ? "more" : after < before ? "fewer" : "as many";
}

function _caption(model) {
  const held = model.heldOut.map(f => `${f.position} frame ${f.frame}`).join(", ");
  const found = { more: "It finds more cells than the built-in model.", fewer: "It finds fewer cells than the built-in model.", "as many": "It finds as many cells as the built-in model." };
  return [
    `Trained on ${_frames(model.trainedOn)}, tested on ${held}.`,
    found[verdict(model.comparison)],
    model.sharesPosition ? "Tested on the same position it learned from, so expect less on others." : "",
    model.otherPresmoothing ? `${_frames(model.otherPresmoothing)} had been corrected at another pre-smoothing.` : "",
    "More cells found is better; less of everything else is better.",
    model.comparison.not_followed ? `Not compared over time: ${model.comparison.not_followed}` : "",
  ].filter(Boolean).join(" ");
}

function _model(model) {
  const { comparison } = model;
  const rows = comparison.found_at.map((at, i) => [
    `Cells found, overlap over ${Math.round(100 * at)}%`,
    ...["built_in", "trained"].map(k => {
      const score = comparison.held_out[k].scores[i];
      return _percent(score === null ? null : 100 * score);
    }),
  ]);
  const { built_in, trained } = comparison.in_empty_frames;
  rows.push(["Cells found in empty frames (count)", String(built_in), String(trained)]);
  if (comparison.followed.trained) {
    for (const [key, name] of STEADY) rows.push([name, _percent(comparison.followed.built_in[key]), _percent(comparison.followed.trained[key])]);
  }
  const where = document.createElement("code");
  where.textContent = model.path;
  const table = document.createElement("table");
  table.createCaption().textContent = _caption(model);
  const cell = (tag, text, scope) => {
    const el = document.createElement(tag);
    el.textContent = text;
    if (scope) el.scope = scope;
    return el;
  };
  const head = table.createTHead().insertRow();
  head.append(cell("th", "", ""), cell("th", "Built-in", "col"), cell("th", "Trained", "col"));
  const body = table.createTBody();
  for (const [name, before, after] of rows) {
    body.insertRow().append(cell("th", name, "row"), cell("td", before), cell("td", after));
  }
  const use = document.createElement("button");
  use.type = "button";
  const box = $(ROLES[model.role].box);
  const label = () => {
    use.disabled = box.value.trim() === model.path;
    use.textContent = use.disabled ? "In use" : `Use as the ${ROLES[model.role].name} model`;
  };
  use.addEventListener("click", async () => {
    if (verdict(comparison) === "fewer"
        && !await askFirst("This model finds fewer cells than the built-in one on the frames held out. Use it anyway?", "Use it")) return;
    box.value = model.path;
    box.dispatchEvent(new Event("change", { bubbles: true }));
    _refresh();
  });
  label();
  const item = document.createElement("div");
  item.append(where, ...(model.picture ? [_picture(model)] : []), table, use);
  return item;
}

/** The held-out frame three times: as corrected, by the built-in model, by this one. */
function _picture(model) {
  const figure = document.createElement("figure");
  const heads = document.createElement("figcaption");
  for (const text of ["Your correction", "Built-in", "Trained"]) {
    const head = document.createElement("span");
    head.textContent = text;
    heads.append(head);
  }
  const image = document.createElement("img");
  image.alt = "A held-out frame: as corrected, by the built-in model, and by the trained one";
  const note = document.createElement("p");
  note.className = "field-help";
  note.textContent = "The piece of a held-out frame where the models are most often wrong or disagree. Red: a cell that matches none of yours.";
  figure.append(heads, image, note);
  api(`/api/segmentation/training/picture?model=${encodeURIComponent(model.path)}`)
    .then(res => res.ok ? res.json() : null)
    .then(data => { if (data) image.src = data.picture; else figure.remove(); })
    .catch(() => figure.remove());
  return figure;
}

async function _start() {
  const role = $("segTrainingRole").value;
  $("segTrainingStart").disabled = true;
  _say(DOING.start);
  try {
    const res = await api("/api/segmentation/training/start", { method: "POST", body: { role, settings: _settings() } });
    if (res.ok) { _refresh(); return; }
    _say((await res.json()).error || `The training could not start (${res.status}).`);
  } catch (err) {
    _say(`The training could not start: ${err}`);
  }
  _offer();
}

async function _stop() {
  if (!await askFirst("Stop the training? Nothing of it is saved.", "Stop")) return;
  await api("/api/segmentation/training/stop", { method: "POST", body: {} });
  _refresh();
}

/** Wire the panel; `settings` returns the page's settings as a save would send them. */
export function initSegTraining(settings) {
  _settings = settings;
  // Its menu is no setting: a change must not reach the page's autosave.
  for (const type of ["input", "change"]) $("segTrainingField").addEventListener(type, evt => evt.stopPropagation());
  $("segTrainingStart").addEventListener("click", _start);
  $("segTrainingStop").addEventListener("click", _stop);
  $("segTrainingRole").addEventListener("change", _offer);
  for (const { box } of Object.values(ROLES)) {
    // Capture: the channels are ticked before the page reads them to save.
    $(box).addEventListener("change", _applies, true);
    $(box).addEventListener("change", _refresh);
  }
}
