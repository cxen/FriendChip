/* staging.js — "Work locally" (rclone) section under Experiment.
 *
 * Stage an experiment onto a local disk so the pipeline's many small reads and
 * writes stay off the share, then copy the results back. The raw image is never
 * copied: it is read once, sequentially, already at line rate.
 */

import { $, api, log } from './utils.js';
import { state } from './state.js';
import { selectSourceDirectory } from './setup.js';


function human(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let v = bytes, i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${i === 0 ? v : v.toFixed(1)} ${units[i]}`;
}

// A path is data, not markup: it comes from the config and from rclone, so it
// is escaped before it can reach innerHTML.
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

// Paths are the hardest thing to read in this panel — long, unbroken, and
// buried mid-sentence. Render them as <code> so they are legible at a glance
// and wrap instead of stretching the card.
const path = (p) => `<code class="path">${esc(p)}</code>`;  // safe-html: esc()

// Server messages name paths too. Substitute the paths we KNOW, by exact
// string, longest first — never by pattern: an experiment path legitimately
// contains spaces ("…/Lab share/Scope A/…"), so any
// whitespace-delimited regex would cut it in half.
function withPaths(message, ...known) {
  let out = esc(message || "");
  for (const p of known.filter(Boolean).sort((a, b) => b.length - a.length)) {
    out = out.split(esc(p)).join(path(p));
  }
  return out;
}

function setStatus(html, kind = "") {
  const el = $("stagingStatus");
  if (!el) return;
  el.innerHTML = html;
  el.style.color = kind === "error" ? "var(--danger, #d33)"
    : kind === "warn" ? "var(--warn, #d90)" : "";
}

function renderPushBackOptions(options) {
  const host = $("stagingBackOptions");
  if (!host) return;
  host.innerHTML = "";
  for (const opt of options) {
    const label = document.createElement("label");
    label.className = "check-option";
    label.style.display = "block";
    label.title = opt.note;
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.id = `stagingBack-${opt.key}`;
    cb.checked = Boolean(opt.default);
    label.appendChild(cb);
    const text = document.createElement("span");
    // The note carries the reason a heavy tree is off by default (regenerable),
    // which is the whole basis of the choice — keep it visible, not just a tooltip.
    text.innerHTML = ` ${esc(opt.label)} <span class="label-hint">— ${esc(opt.note)}</span>`;
    label.appendChild(text);
    host.appendChild(label);
  }
}

function selectedPushBack() {
  return [...document.querySelectorAll('#stagingBackOptions input[type=checkbox]')]
    .filter((cb) => cb.checked)
    .map((cb) => cb.id.replace("stagingBack-", ""));
}

function applyPushProgress(push) {
  const row = $("stagingProgressRow");
  const fill = $("stagingProgressFill");
  const label = $("stagingProgressLabel");
  if (!row || !fill || !label) return;
  if (!push || push.state === "idle") { row.style.display = "none"; return; }
  row.style.display = "";
  // A copy-back runs one rclone process PER TREE, so `bytes`/`totalBytes` are
  // the CURRENT tree's and restart at every one — and stay 0 for the whole of
  // its scan, which over SMB on Tiff/ is minutes. A bar driven by those alone
  // returns to 0% up to six times in one Finish and reads as a stalled
  // transfer. Folding the tree position in keeps it monotone across the whole
  // operation, and naming the tree is what makes each restart legible.
  const count = push.treeCount || 0;
  const index = push.treeIndex || 0;
  const frac = push.totalBytes ? push.bytes / push.totalBytes : 0;
  const overall = count ? (Math.max(index - 1, 0) + frac) / count : frac;
  const pct = push.state === "done" ? 100 : Math.round(overall * 100);
  fill.style.width = `${pct}%`;
  // `bytesDone` is what the earlier trees moved: the one number here that only
  // ever grows, so the scan phase still has something alive to show.
  const where = count ? `${index} of ${count} · ${push.tree} — ` : "";
  const done = push.bytesDone ? `  ${human(push.bytesDone)} done` : "";
  label.textContent = push.totalBytes
    ? `${where}${pct}%  ${push.detail || ""}`
    : `${where}scanning…${push.detail ? `  ${push.detail}` : ""}${done}`;
  if (push.state === "done" || push.state === "failed") {
    label.textContent = push.message || label.textContent;
  }
}

export async function refreshStagingStatus() {
  let data;
  try {
    const res = await api("/api/staging/status");
    if (!res.ok) return;
    data = await res.json();
  } catch { return; }

  state.staging = data;
  const card = $("section-staging");
  if (!card) return;

  if (!data.rcloneAvailable) {
    setStatus("rclone is not installed &mdash; install it to use a local working directory.", "warn");
    for (const id of ["stagingPreflight", "stagingPrepare"]) {
      const b = $(id); if (b) b.disabled = true;
    }
    return;
  }

  // The origin's own config names where its work went. Without this panel the
  // origin is indistinguishable from an experiment that was never started — no
  // Tiff/, no crop rectangles, no reports — which is how staged settings came to
  // look like they had been lost.
  const elsewhere = $("stagingElsewhere");
  if (elsewhere) {
    const target = data.stagedElsewhere;
    elsewhere.style.display = target ? "" : "none";
    if (target) {
      const text = $("stagingElsewhereText");
      if (text) {
        text.innerHTML =
          `This experiment is being worked on in ${path(target)}.<br>` +
          "Open it to keep working; <em>Finish working locally</em> there brings it back.";
      }
      elsewhere.dataset.target = target;
    }
  }

  const back = $("stagingBack");
  if (data.staged) {
    setStatus(
      `Working locally in ${path(data.workingDirectory)}<br>` +
      `Raw images are read from ${path(data.originDirectory)}`
    );
    const wd = $("stagingWorkDir");
    if (wd && !wd.value) wd.value = data.workingDirectory;
    const originLabel = $("stagingOriginLabel");
    if (originLabel) originLabel.innerHTML = `&mdash; ${path(data.originDirectory)}`;
    if (back) back.style.display = "";
    if (!$("stagingBackOptions")?.childElementCount)
      renderPushBackOptions(data.pushBackOptions || []);
    applyPushProgress(data.push);
  } else if (back) {
    back.style.display = "none";
  }
}

async function doPreflight() {
  const workDir = $("stagingWorkDir")?.value?.trim();
  if (!workDir) { setStatus("Choose a working directory first.", "error"); return null; }
  setStatus("Checking…");
  const res = await api("/api/staging/preflight", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workingDirectory: workDir }),
  });
  const data = await res.json();
  const lines = [];
  if (data.imageBytes) lines.push(`raw image ${human(data.imageBytes)}`);
  if (data.estimatedNeedBytes) lines.push(`needs about ${human(data.estimatedNeedBytes)}`);
  if (data.freeBytes) lines.push(`${human(data.freeBytes)} free`);
  const summary = lines.join(" · ");
  // The server appends the experiment's own name to whatever was typed, so say
  // where the data will actually land before the user commits to it.
  const dest = data.workingDirectory
    ? `Will stage into ${path(data.workingDirectory)}<br>` : "";
  const known = [data.workingDirectory, data.originDirectory];
  if (data.problems?.length)
    setStatus(withPaths(`${data.problems.join(" ")} ${summary}`, ...known), "error");
  else if (data.warnings?.length)
    setStatus(`${dest}${withPaths(`${data.warnings.join(" ")} ${summary}`, ...known)}`, "warn");
  else setStatus(`${dest}Looks fine &mdash; ${esc(summary)}`);
  return data;
}

export function initStaging() {
  $("stagingPreflight")?.addEventListener("click", () => { doPreflight(); });

  $("stagingPrepare")?.addEventListener("click", async () => {
    const pre = await doPreflight();
    if (!pre) return;
    if (!pre.ok) return;               // hard problems: rclone missing, no origin
    const dest = pre.workingDirectory ? `Will stage into:\n${pre.workingDirectory}\n\n` : "";
    if (pre.warnings?.length &&
        !confirm(`${dest}${pre.warnings.join("\n\n")}\n\nProceed anyway?`)) return;

    const workDir = $("stagingWorkDir").value.trim();
    setStatus("Preparing working directory…");
    const res = await api("/api/staging/prepare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ workingDirectory: workDir }),
    });
    const data = await res.json();
    if (!data.ok) { setStatus(withPaths(data.message || "Failed to prepare.",
        data.workingDirectory, data.originDirectory), "error"); return; }
    log(data.message);
    // FULL reload, not `state.mergeConfig`. Staging switches the whole
    // experiment, which is the exact opposite of the case mergeConfig exists
    // for: it is the SILENT auto-save path that deliberately never re-runs the
    // populate* functions, so that an auto-save cannot clobber the section a
    // user is mid-edit in. Using it here left every other panel — Pipeline
    // Settings above all, plus Movies, Optical Flow, Notifications, the
    // Bio2TIFF selection, the crop positions and the stage statuses — showing
    // the PRE-staging experiment and auto-saving those stale values back into
    // the new config. `state.refresh()` re-reads /api/state and re-populates
    // everything, which is what a directory change means.
    state.setConfig?.(data.config);
    await state.refresh?.();
    await refreshStagingStatus();
  });

  const push = async (dryRun) => {
    const selected = selectedPushBack();
    if (!selected.length) { setStatus("Select at least one thing to copy back.", "error"); return; }
    const res = await api("/api/staging/push-back", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ selected, dryRun }),
    });
    const data = await res.json();
    if (!data.ok) { setStatus(withPaths(data.message || "Copy-back failed to start.",
        state.staging?.workingDirectory, state.staging?.originDirectory), "error"); return; }
    log(dryRun ? "Copy-back dry run started." : "Copy-back started.");
    const poll = setInterval(async () => {
      await refreshStagingStatus();
      const st = state.staging?.push?.state;
      if (st === "done" || st === "failed") clearInterval(poll);
    }, 1000);
  };

  $("stagingPush")?.addEventListener("click", () => push(false));
  $("stagingPushDry")?.addEventListener("click", () => push(true));

  $("stagingOpenWorking")?.addEventListener("click", async () => {
    const target = $("stagingElsewhere")?.dataset?.target;
    if (!target) return;
    // The directory picker's own door, so this is exactly the switch a user
    // would have made by hand — full reload of every panel included.
    await selectSourceDirectory(target);
    await refreshStagingStatus();
  });

  $("stagingFinish")?.addEventListener("click", async () => {
    const selected = selectedPushBack();
    if (!selected.length) { setStatus("Select at least one thing to copy back.", "error"); return; }
    // Captured before the switch: once the server unstages, `state.staging` no
    // longer names either directory, and the closing message names both.
    const originBefore = state.staging?.originDirectory || "";
    const workDirBefore = state.staging?.workingDirectory || "";
    const origin = originBefore || "the original location";
    if (!confirm(
      `Move the selected results and the settings back to:\n${origin}\n\n` +
      `They are copied, checked, then REMOVED from ${workDirBefore || "the working directory"}.`)) return;
    const res = await api("/api/staging/finish", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ selected }),
    });
    const data = await res.json();
    if (!data.ok) { setStatus(withPaths(data.message || "Could not finish.",
        state.staging?.workingDirectory, state.staging?.originDirectory), "error"); return; }
    log("Finishing: copying back and returning the experiment to its original location.");
    const poll = setInterval(async () => {
      await refreshStagingStatus();
      const st = state.staging?.push?.state;
      if (st === "failed") clearInterval(poll);
      if (st === "done") {
        clearInterval(poll);
        // The progress row lives inside the copy-back panel, which finishing
        // hides — so the closing message has to be re-homed or it vanishes at the
        // moment it matters most ("the working directory can now be deleted").
        const message = state.staging?.push?.message;
        // The server has already re-pointed itself at the origin; re-read
        // everything rather than merging, for the same reason `prepare` does —
        // this is an experiment switch, not a field edit.
        await state.refresh?.();
        await refreshStagingStatus();
        if (message) setStatus(withPaths(message, workDirBefore, originBefore));
      }
    }, 1000);
  });
}
