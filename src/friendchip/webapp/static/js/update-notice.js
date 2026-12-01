/* update-notice.js — "a newer FriendChip release exists".
 *
 * Reads GET /api/update, which answers from a per-user cache the server fills
 * from a background check at startup (at most once a day). The release text
 * comes from GitHub, so every word is set as text, never as markup, and every
 * link is the one the server built from the version. The notice stays hidden
 * (inline display) unless a newer release exists and this version has not been
 * dismissed; Dismiss is per version, stored by the server in the same cache. */

import { api } from './utils.js';

const RETRY_MS = 3000;
const MAX_TRIES = 4;

function render(payload) {
  const box = document.getElementById("updateNotice");
  if (!box) return;
  const update = payload && payload.enabled ? payload.update : null;
  if (!update || payload.dismissed) {
    box.style.display = "none";
    return;
  }
  document.getElementById("updateNoticeTitle").textContent =
    `FriendChip ${update.version} is available (you have ${payload.installed})`;
  const list = document.getElementById("updateNoticeHighlights");
  list.replaceChildren(...(update.highlights || []).map(text => {
    const li = document.createElement("li");
    li.textContent = text;
    return li;
  }));
  document.getElementById("updateNoticeNews").style.display =
    (update.highlights || []).length ? "" : "none";
  document.getElementById("updateNoticeChangelog").href = update.changelog_url;
  document.getElementById("updateNoticeHowTo").href = update.guide_url;
  const dismiss = document.getElementById("updateNoticeDismiss");
  dismiss.onclick = async () => {
    box.style.display = "none";
    try {
      await api("/api/update/dismiss", { method: "POST", body: { version: update.version } });
    } catch (err) {
      // Hidden for this page either way; the next start asks again.
    }
  };
  box.style.display = "";
}

async function check(tries = 1) {
  let payload = null;
  try {
    const res = await api("/api/update");
    if (!res.ok) return;
    payload = await res.json();
  } catch (err) {
    return;   // an update notice never gets in the way
  }
  render(payload);
  // The server's check may still be running when the page first loads.
  if (payload && payload.checking && tries < MAX_TRIES) {
    setTimeout(() => check(tries + 1), RETRY_MS);
  }
}

check();
