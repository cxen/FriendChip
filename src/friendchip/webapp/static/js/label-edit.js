/* label-edit.js — the operations of the mask editor on the labels themselves.
 *
 * No page here: segmentation-editor.js draws and listens, this file changes the labels
 * and keeps the history. One number per pixel, 0 for background, 16 bits throughout. */

export const MAX_LABEL = 65535;

/** The labels in `text` (training_pairs.encode_labels): 16 bits, low byte first. */
export function decodeLabels(text) {
  const raw = atob(text);
  const labels = new Uint16Array(raw.length / 2);
  for (let i = 0; i < labels.length; i++) {
    labels[i] = raw.charCodeAt(2 * i) | (raw.charCodeAt(2 * i + 1) << 8);
  }
  return labels;
}

/** `labels` as the text a save sends. */
export function encodeLabels(labels) {
  const parts = [];
  for (let from = 0; from < labels.length; from += 8192) {
    const bytes = [];
    for (const label of labels.subarray(from, from + 8192)) bytes.push(label & 255, label >> 8);
    parts.push(String.fromCharCode(...bytes));
  }
  return btoa(parts.join(""));
}

/** The pixels of the line between two pixels, each sharing a side with the next, so that
 * nothing passes through it cornerwise. */
export function linePixels(x0, y0, x1, y1) {
  const dx = Math.abs(x1 - x0), dy = Math.abs(y1 - y0);
  const sx = x0 < x1 ? 1 : -1, sy = y0 < y1 ? 1 : -1;
  const out = [[x0, y0]];
  for (let x = x0, y = y0, ix = 0, iy = 0; ix < dx || iy < dy;) {
    if ((1 + 2 * ix) * dy < (1 + 2 * iy) * dx) { x += sx; ix += 1; }
    else { y += sy; iy += 1; }
    out.push([x, y]);
  }
  return out;
}

const _sameLink = (a, b) => (a[0] === b[0] && a[1] === b[1]) || (a[0] === b[1] && a[1] === b[0]);

export class LabelEdit {
  /** `minPiece`: a part cut off smaller than this stays with the cell. */
  constructor(labels, width, height, links = [], minPiece = 1) {
    this.labels = labels;
    this.width = width;
    this.height = height;
    this.links = links;
    this.minPiece = minPiece;
    this._done = [];
    this._undone = [];
    this._step = null;   // what the step being made has changed: pixel -> label before
  }

  at(x, y) {
    return x < 0 || y < 0 || x >= this.width || y >= this.height
      ? 0 : this.labels[y * this.width + x];
  }

  /* ── history ── */

  /** The last step made, to tell whether anything changed since a save. */
  get last() { return this._done.at(-1) || null; }
  get canUndo() { return this._done.length > 0; }
  get canRedo() { return this._undone.length > 0; }

  /** Open a step; what is set until `commit` is undone together. */
  begin() { this._step = { before: new Map(), links: this.links }; }

  /** Close the step; false when it changed nothing. */
  commit() {
    const { before, links } = this._step;
    this._step = null;
    const pixels = Uint32Array.from([...before.keys()].filter(i => before.get(i) !== this.labels[i]));
    if (!pixels.length && links === this.links) return false;
    this._done.push({
      pixels,
      before: Uint16Array.from(pixels, i => before.get(i)),
      after: Uint16Array.from(pixels, i => this.labels[i]),
      linksBefore: links,
      linksAfter: this.links,
    });
    this._undone = [];
    return true;
  }

  undo() {
    const step = this._done.pop();
    if (!step) return false;
    step.pixels.forEach((i, k) => { this.labels[i] = step.before[k]; });
    this.links = step.linksBefore;
    this._undone.push(step);
    return true;
  }

  redo() {
    const step = this._undone.pop();
    if (!step) return false;
    step.pixels.forEach((i, k) => { this.labels[i] = step.after[k]; });
    this.links = step.linksAfter;
    this._done.push(step);
    return true;
  }

  _set(i, label) {
    if (!this._step.before.has(i)) this._step.before.set(i, this.labels[i]);
    this.labels[i] = label;
  }

  _one(change) {
    this.begin();
    change();
    return this.commit();
  }

  /* ── strokes: between begin() and commit() ── */

  _stroke(x0, y0, x1, y1, radius, change) {
    for (const [cx, cy] of linePixels(x0, y0, x1, y1)) {
      for (let y = Math.max(0, cy - radius); y <= Math.min(this.height - 1, cy + radius); y++) {
        for (let x = Math.max(0, cx - radius); x <= Math.min(this.width - 1, cx + radius); x++) {
          if ((x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2) change(y * this.width + x);
        }
      }
    }
  }

  /** Give the background under the stroke to `label`; another cell is never painted over. */
  paint(label, x0, y0, x1, y1, radius) {
    this._stroke(x0, y0, x1, y1, radius, i => { if (!this.labels[i]) this._set(i, label); });
  }

  erase(x0, y0, x1, y1, radius) {
    this._stroke(x0, y0, x1, y1, radius, i => { if (this.labels[i]) this._set(i, 0); });
  }

  /* ── whole cells: one step each ── */

  /** A number no cell has, or 0 when all are taken. */
  freeLabel() {
    const taken = new Uint8Array(MAX_LABEL + 1);
    for (const label of this.labels) taken[label] = 1;
    return Math.max(0, taken.indexOf(0, 1));
  }

  remove(label) {
    return this._one(() => {
      this.labels.forEach((here, i) => { if (here === label) this._set(i, 0); });
      if (this.links.some(l => l.includes(label))) this.links = this.links.filter(l => !l.includes(label));
    });
  }

  /** `other` becomes part of `label`, its links with it. */
  merge(label, other) {
    return this._one(() => {
      this.labels.forEach((here, i) => { if (here === other) this._set(i, label); });
      if (!this.links.some(l => l.includes(other))) return;
      const links = [];
      for (const link of this.links) {
        const moved = link.map(l => (l === other ? label : l));
        if (moved[0] !== moved[1] && !links.some(l => _sameLink(l, moved))) links.push(moved);
      }
      this.links = links;
    });
  }

  touch(label, other) {
    const { width, height, labels } = this;
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        if (labels[y * width + x] !== label) continue;
        for (let dy = -1; dy <= 1; dy++) {
          for (let dx = -1; dx <= 1; dx++) if (this.at(x + dx, y + dy) === other) return true;
        }
      }
    }
    return false;
  }

  /** Link two touching labels as parts of one cell, or unlink them. */
  toggleLink(label, other) {
    const link = [label, other];
    return this._one(() => {
      const without = this.links.filter(l => !_sameLink(l, link));
      this.links = without.length < this.links.length ? without : [...this.links, link];
    });
  }

  /** Cut along a line every cell it crosses from side to side; how many were cut. A cell
   * that holds an end of the line is not crossed. The pixels on the line stay cells. */
  split(x0, y0, x1, y1) {
    const ends = [this.at(x0, y0), this.at(x1, y1)];
    const line = new Set();
    for (const [x, y] of linePixels(x0, y0, x1, y1)) {
      const label = this.at(x, y);
      if (label && !ends.includes(label)) line.add(y * this.width + x);
    }
    let cut = 0;
    this._one(() => {
      const seen = new Set();
      for (const start of line) {
        if (seen.has(start)) continue;
        const whole = this._piece(start, seen, null);
        if (this._cut(whole, line)) cut += 1;
      }
    });
    return cut;
  }

  /** Cut one connected piece along `line`; false when that leaves it in one part. */
  _cut(whole, line) {
    const label = this.labels[whole[0]];
    const seen = new Set(), parts = [];
    for (const i of whole) {
      if (!line.has(i) && !seen.has(i)) parts.push(this._piece(i, seen, line));
    }
    const cells = parts.filter(p => p.length >= this.minPiece).sort((a, b) => b.length - a.length);
    if (cells.length < 2) return false;
    // The rest, the line itself and any sliver, joins the nearest part.
    const part = new Map();
    let edge = [];
    cells.forEach((pixels, k) => pixels.forEach(i => { part.set(i, k); edge.push(i); }));
    const rest = new Set(whole.filter(i => !part.has(i)));
    while (edge.length && rest.size) {
      const next = [];
      for (const i of edge) {
        for (const n of this._around(i)) {
          if (rest.delete(n)) { part.set(n, part.get(i)); next.push(n); }
        }
      }
      edge = next;
    }
    for (let k = 1; k < cells.length; k++) {
      const number = this.freeLabel();
      if (!number) return k > 1;
      for (const [i, of] of part) if (of === k) this._set(i, number);
      const links = this.links.filter(l => l.includes(label)).map(l => l.map(n => (n === label ? number : n)));
      if (links.length) this.links = [...this.links, ...links];
    }
    return true;
  }

  _around(i) {
    const x = i % this.width, y = (i - x) / this.width, out = [];
    for (let dy = -1; dy <= 1; dy++) {
      for (let dx = -1; dx <= 1; dx++) {
        const nx = x + dx, ny = y + dy;
        if ((dx || dy) && nx >= 0 && ny >= 0 && nx < this.width && ny < this.height) out.push(ny * this.width + nx);
      }
    }
    return out;
  }

  /** The pixels of the label at `start` connected to it, corners included, without
   * crossing `wall`; each is added to `seen`. */
  _piece(start, seen, wall) {
    const label = this.labels[start], out = [start];
    seen.add(start);
    for (let k = 0; k < out.length; k++) {
      for (const n of this._around(out[k])) {
        if (this.labels[n] === label && !seen.has(n) && !wall?.has(n)) { seen.add(n); out.push(n); }
      }
    }
    return out;
  }

  /** Take the labels and links as the server saved them, as a step that can be undone. */
  take(labels, links) {
    return this._one(() => {
      labels.forEach((label, i) => { if (label !== this.labels[i]) this._set(i, label); });
      const same = links.length === this.links.length && links.every(l => this.links.some(m => _sameLink(l, m)));
      if (!same) this.links = links;
    });
  }
}
