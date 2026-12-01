/* simple-tabs.js — Notifications, Inspect, HPC/SLURM, Advanced JSON */

import { storedOn, api, logAdvanced, parseConfig, wireAutosave, optionEl } from './utils.js';
import { state } from './state.js';

// Show only the selected backend's field group. Inline style, not a `.hidden`
// class: app.css marks `.hidden` `!important`, so a class here would win over
// this and the group could never be shown again.
function _selectedServices() {
  return ["telegram", "discord", "email"].filter(
    (name) => document.getElementById("notifUse" + name[0].toUpperCase() + name.slice(1))?.checked
  );
}

// Show a service's field group only while that service is ticked. Inline style,
// not a `.hidden` class: `.hidden` carries `!important` and would win over this.
function _syncNotifBackendVisibility() {
  const on = new Set(_selectedServices());
  for (const [name, id] of [
    ["telegram", "notifTelegramGroup"],
    ["discord", "notifDiscordGroup"],
    ["email", "notifEmailGroup"],
  ]) {
    const el = document.getElementById(id);
    if (el) el.style.display = on.has(name) ? "" : "none";
  }
  // The sendmail path only means anything under the sendmail transport.
  const transport = document.getElementById("notifEmailTransport")?.value || "smtp";
  const pathField = document.getElementById("notifSendmailPathField");
  if (pathField) pathField.style.display = transport === "sendmail" ? "" : "none";
  for (const id of ["notifSmtpHost", "notifSmtpPort", "notifSmtpStarttls",
                    "notifSmtpUserEnv", "notifSmtpPasswordEnv", "notifSmtpCaBundle"]) {
    const field = document.getElementById(id)?.closest(".field")
      || document.getElementById(id)?.closest(".check-option");
    if (field) field.style.opacity = transport === "sendmail" ? "0.45" : "";
  }
}

export function populateNotifications(config) {
  const notif = config.notifications || {};
  const services = notif.backend == null
    ? ["telegram"]
    : (Array.isArray(notif.backend) ? notif.backend : [notif.backend]);
  const enabled = document.getElementById("notifEnabled");
  const chatId = document.getElementById("notifChatId");
  const tokenEnv = document.getElementById("notifTokenEnv");
  const chatIdEnv = document.getElementById("notifChatIdEnv");
  const apiIdEnv = document.getElementById("notifApiIdEnv");
  const apiHashEnv = document.getElementById("notifApiHashEnv");
  const topics = document.getElementById("notifTopics");
  // "none" is a deliberate off switch, so it selects nothing.
  const on = new Set(services.includes("none") ? [] : services);
  for (const name of ["telegram", "discord", "email"]) {
    const box = document.getElementById("notifUse" + name[0].toUpperCase() + name.slice(1));
    if (box) box.checked = on.has(name);
  }
  if (enabled) enabled.checked = storedOn(notif.telegram_enabled);
  if (chatId) chatId.value = notif.telegram_chat_id != null ? notif.telegram_chat_id : "";
  if (tokenEnv) tokenEnv.value = notif.telegram_bot_token_env || "FRIENDCHIP_TELEGRAM_TOKEN";
  if (chatIdEnv) chatIdEnv.value = notif.telegram_chat_id_env || "FRIENDCHIP_TELEGRAM_CHAT_ID";
  if (apiIdEnv) apiIdEnv.value = notif.telegram_api_id_env || "FRIENDCHIP_TELEGRAM_API_ID";
  if (apiHashEnv) apiHashEnv.value = notif.telegram_api_hash_env || "FRIENDCHIP_TELEGRAM_API_HASH";
  if (topics) topics.checked = storedOn(notif.telegram_topics);

  const dEnabled = document.getElementById("notifDiscordEnabled");
  const dThreads = document.getElementById("notifDiscordThreads");
  const dHookEnv = document.getElementById("notifDiscordWebhookEnv");
  const dHookUrl = document.getElementById("notifDiscordWebhookUrl");
  if (dEnabled) dEnabled.checked = storedOn(notif.discord_enabled);
  if (dThreads) dThreads.checked = storedOn(notif.discord_threads);
  if (dHookEnv) dHookEnv.value = notif.discord_webhook_url_env || "FRIENDCHIP_DISCORD_WEBHOOK";
  if (dHookUrl) dHookUrl.value = notif.discord_webhook_url != null ? notif.discord_webhook_url : "";

  const eEnabled = document.getElementById("notifEmailEnabled");
  const eThreads = document.getElementById("notifEmailThreads");
  const eTo = document.getElementById("notifEmailTo");
  const eFrom = document.getElementById("notifEmailFrom");
  const eHost = document.getElementById("notifSmtpHost");
  const ePort = document.getElementById("notifSmtpPort");
  const eTls = document.getElementById("notifSmtpStarttls");
  const eUserEnv = document.getElementById("notifSmtpUserEnv");
  const ePassEnv = document.getElementById("notifSmtpPasswordEnv");
  const eCaBundle = document.getElementById("notifSmtpCaBundle");
  const eCap = document.getElementById("notifEmailMaxAttachmentMb");
  if (eEnabled) eEnabled.checked = storedOn(notif.email_enabled);
  if (eThreads) eThreads.checked = storedOn(notif.email_threads);
  if (eTo) eTo.value = notif.email_to != null ? notif.email_to : "";
  if (eFrom) eFrom.value = notif.email_from != null ? notif.email_from : "";
  if (eHost) eHost.value = notif.smtp_host != null ? notif.smtp_host : "";
  if (ePort) ePort.value = notif.smtp_port != null ? notif.smtp_port : 587;
  if (eTls) eTls.checked = storedOn(notif.smtp_starttls);
  if (eUserEnv) eUserEnv.value = notif.smtp_user_env || "FRIENDCHIP_SMTP_USER";
  if (ePassEnv) ePassEnv.value = notif.smtp_password_env || "FRIENDCHIP_SMTP_PASSWORD";
  if (eCaBundle) eCaBundle.value = notif.smtp_ca_bundle != null ? notif.smtp_ca_bundle : "";
  if (eCap) eCap.value = notif.email_max_attachment_mb != null ? notif.email_max_attachment_mb : 20;
  const eTransport = document.getElementById("notifEmailTransport");
  const eSendmail = document.getElementById("notifSendmailPath");
  if (eTransport) eTransport.value = notif.email_transport || "smtp";
  if (eSendmail) eSendmail.value = notif.sendmail_path || "/usr/sbin/sendmail";
  _syncNotifBackendVisibility();
}

async function populateInspectFileList() {
  const select = document.getElementById("inspectFileSelect");
  if (!select) return;
  try {
    const res = await api("/api/bio2tiff/files");
    const data = await res.json();
    const files = data.files || [];
    while (select.options.length > 1) select.remove(1);
    for (const f of files) {
      const mb = f.sizeBytes != null ? ` (${(f.sizeBytes / 1e6).toFixed(0)} MB)` : "";
      select.appendChild(optionEl(f.path, f.name + mb));
    }
    if (!files.length) {
      const opt = optionEl("", "— no .lif/.nd2 files found in source directory —");
      opt.disabled = true;
      select.appendChild(opt);
    }
  } catch (_) {}
}

function _inspectFilePath() {
  const manual = document.getElementById("inspectFilePath")?.value?.trim();
  if (manual) return manual;
  return document.getElementById("inspectFileSelect")?.value || "";
}

async function runInspect(withPosition) {
  const filePath = _inspectFilePath();
  const statusEl = document.getElementById("inspectStatus");
  const outputEl = document.getElementById("inspectOutput");
  if (!filePath) { if (statusEl) statusEl.textContent = "Select or enter a file path first."; return; }
  if (statusEl) statusEl.textContent = "Scanning…";
  if (outputEl) outputEl.textContent = "";
  const params = new URLSearchParams({ file: filePath });
  if (withPosition) {
    const pos = document.getElementById("inspectPosition")?.value?.trim();
    if (pos) params.set("position", pos);
  }
  const engine = document.getElementById("inspectEngine")?.value || "auto";
  if (engine !== "auto") params.set("engine", engine);
  if (document.getElementById("inspectFullXml")?.checked) params.set("full_xml", "1");
  try {
    const res = await api("/api/inspect?" + params.toString());
    const data = await res.json();
    if (outputEl) outputEl.textContent = JSON.stringify(data, null, 2);
    if (statusEl) {
      statusEl.textContent = data.error
        ? "Error — see output below."
        : `Done. ${data.n_positions != null ? data.n_positions + " position(s) found." : ""}`;
    }
  } catch (e) {
    if (statusEl) statusEl.textContent = "Request failed: " + e;
  }
}

function slurmSettings() {
  return {
    hpc_experiment_path: document.getElementById("slurmExpPath").value.trim(),
    hpc_repo_dir:        document.getElementById("slurmRepoDir").value.trim(),
    share_root_local:    document.getElementById("slurmShareLocal").value.trim(),
    share_root_hpc:      document.getElementById("slurmShareHpc").value.trim(),
    account:             document.getElementById("slurmAccount").value.trim(),
    email:               document.getElementById("slurmEmail").value.trim(),
    cpu_partition:       document.getElementById("slurmCpuPart").value.trim(),
    gpu_partition:       document.getElementById("slurmGpuPart").value.trim(),
    gpu_gres:            document.getElementById("slurmGres").value.trim(),
    array_concurrency:   parseInt(document.getElementById("slurmConcurrency").value, 10) || 2,
    array_positions_per_task: parseInt(document.getElementById("slurmPositionsPerTask").value, 10) || 1,
    cuda_module:         document.getElementById("slurmCuda").value.trim(),
  };
}

async function generateSlurm() {
  const status = document.getElementById("slurmStatus");
  const out = document.getElementById("slurmOutput");
  const settings = slurmSettings();
  // Blank is fine when the share roots can derive it — the server resolves and
  // reports which route it took, so a wrong guess is visible rather than silent.
  const canDerive = settings.share_root_local && settings.share_root_hpc;
  if (!settings.hpc_experiment_path && !canDerive) {
    status.textContent = "Set an HPC experiment path, or both share roots so it can be derived.";
    return;
  }
  if (!settings.hpc_repo_dir)        { status.textContent = "HPC repo dir is required."; return; }
  status.textContent = "Generating…";
  out.textContent = "";
  const res = await api("/api/generate-slurm", { method: "POST", body: { slurm: settings } });
  const data = await res.json();
  if (!res.ok) { status.textContent = "Error: " + (data.error || res.statusText); return; }
  status.textContent = data.message || "Done.";
  out.textContent = (data.scripts || []).map(s => s.path).join("\n");
}

function _buildNotificationsBody() {
  const rawChatId = document.getElementById("notifChatId")?.value?.trim() || null;
  return {
    // A list, always: the server stores a lone selection as a scalar so an
    // unchanged single-service config keeps the shape it has always had.
    backend: _selectedServices(),
    telegramEnabled: document.getElementById("notifEnabled")?.checked ?? false,
    chatId: rawChatId ? parseInt(rawChatId, 10) || rawChatId : null,
    chatIdEnv: document.getElementById("notifChatIdEnv")?.value?.trim() || "FRIENDCHIP_TELEGRAM_CHAT_ID",
    tokenEnv: document.getElementById("notifTokenEnv")?.value?.trim() || "FRIENDCHIP_TELEGRAM_TOKEN",
    apiIdEnv: document.getElementById("notifApiIdEnv")?.value?.trim() || "FRIENDCHIP_TELEGRAM_API_ID",
    apiHashEnv: document.getElementById("notifApiHashEnv")?.value?.trim() || "FRIENDCHIP_TELEGRAM_API_HASH",
    telegramTopics: document.getElementById("notifTopics")?.checked ?? false,
    discordEnabled: document.getElementById("notifDiscordEnabled")?.checked ?? false,
    discordThreads: document.getElementById("notifDiscordThreads")?.checked ?? false,
    discordWebhookEnv: document.getElementById("notifDiscordWebhookEnv")?.value?.trim() || "FRIENDCHIP_DISCORD_WEBHOOK",
    // Blank stays blank: the server turns "" into null ("read the env var"),
    // which is not the same as a literal empty URL.
    discordWebhookUrl: document.getElementById("notifDiscordWebhookUrl")?.value?.trim() || null,
    emailEnabled: document.getElementById("notifEmailEnabled")?.checked ?? false,
    emailThreads: document.getElementById("notifEmailThreads")?.checked ?? false,
    // null, not "", for the same reason as discordWebhookUrl above: a blank
    // field means "unset", which every reader would otherwise special-case.
    emailTo: document.getElementById("notifEmailTo")?.value?.trim() || null,
    emailFrom: document.getElementById("notifEmailFrom")?.value?.trim() || null,
    smtpHost: document.getElementById("notifSmtpHost")?.value?.trim() || null,
    smtpPort: document.getElementById("notifSmtpPort")?.value?.trim() || 587,
    smtpStarttls: document.getElementById("notifSmtpStarttls")?.checked ?? false,
    smtpUserEnv: document.getElementById("notifSmtpUserEnv")?.value?.trim() || "FRIENDCHIP_SMTP_USER",
    smtpPasswordEnv: document.getElementById("notifSmtpPasswordEnv")?.value?.trim() || "FRIENDCHIP_SMTP_PASSWORD",
    smtpCaBundle: document.getElementById("notifSmtpCaBundle")?.value?.trim() || null,
    emailMaxAttachmentMb: document.getElementById("notifEmailMaxAttachmentMb")?.value?.trim() || 20,
    emailTransport: document.getElementById("notifEmailTransport")?.value || "smtp",
    sendmailPath: document.getElementById("notifSendmailPath")?.value?.trim() || "/usr/sbin/sendmail",
  };
}

const _HPC_FIELD_IDS = ['slurmExpPath', 'slurmRepoDir', 'slurmShareLocal', 'slurmShareHpc', 'slurmAccount', 'slurmEmail', 'slurmCpuPart', 'slurmGpuPart', 'slurmGres', 'slurmConcurrency', 'slurmPositionsPerTask', 'slurmCuda'];

function _setHpc(id, value) {
  const el = document.getElementById(id);
  if (el) el.value = value ?? "";
}

/** Clear the HPC form when the experiment changes. See `setConfig` in app.js. */
export function forgetHpcFields() {
  _HPC_FIELD_IDS.forEach(id => _setHpc(id, ""));
}

export function initSimpleTabs() {
  wireAutosave("section-notifications", "notifications", "/api/notifications/settings", _buildNotificationsBody);
  // Swap the visible field group immediately; autosave persists the choice.
  document.querySelectorAll(".notif-service").forEach((el) =>
    el.addEventListener("change", _syncNotifBackendVisibility));
  document.getElementById("notifEmailTransport")?.addEventListener(
    "change", _syncNotifBackendVisibility);

  document.getElementById("inspectScan").onclick = () => runInspect(false);
  document.getElementById("inspectDeep").onclick = () => runInspect(true);
  document.getElementById("inspectFileSelect")?.addEventListener("change", evt => {
    const pathInput = document.getElementById("inspectFilePath");
    if (pathInput && evt.target.value) pathInput.value = "";
  });
  document.querySelector('[data-section="inspect"]')?.addEventListener("click", () => {
    populateInspectFileList();
  });

  document.querySelector('[data-section="hpc"]')?.addEventListener("click", () => {
    // Fill from the CURRENT config, or clear. Every line below used to be
    // `if (value) set(...)`, and the handler returned outright when `slurm` was
    // absent — so opening experiment A's HPC tab and then B's left A's values in
    // the DOM, `slurmSettings` sent them all, and `resolve_hpc_experiment_path`
    // prefers a non-blank `hpc_experiment_path`: B's generated scripts carried
    // A's cluster path, and the endpoint stored it into B's config.
    const s = state.currentConfig?.slurm || {};
    _setHpc("slurmExpPath", s.hpc_experiment_path);
    _setHpc("slurmRepoDir", s.hpc_repo_dir);
    _setHpc("slurmShareLocal", s.share_root_local);
    _setHpc("slurmShareHpc", s.share_root_hpc);
    _setHpc("slurmAccount", s.account);
    _setHpc("slurmEmail", s.email);
    _setHpc("slurmCpuPart", s.cpu_partition);
    _setHpc("slurmGpuPart", s.gpu_partition);
    _setHpc("slurmGres", s.gpu_gres);
    _setHpc("slurmConcurrency", s.array_concurrency);
    _setHpc("slurmPositionsPerTask", s.array_positions_per_task);
    _setHpc("slurmCuda", s.cuda_module);
  });
  document.getElementById("slurmGenerate").onclick = () => generateSlurm();

  document.getElementById("saveRawConfig").onclick = async () => {
    const config = parseConfig();
    const res = await api("/api/save", { method: "POST", body: { config } });
    logAdvanced(await res.text());
    await state.refresh?.();
  };
  document.getElementById("validateRawConfig").onclick = async () => {
    const config = parseConfig();
    const res = await api("/api/validate", { method: "POST", body: { config } });
    logAdvanced(JSON.stringify(await res.json(), null, 2));
  };

  document.getElementById("finishConfig").onclick = async () => { await api("/finish", { method: "POST", body: {} }); window.close(); };
  document.getElementById("finish").onclick = async () => { await api("/finish", { method: "POST", body: {} }); window.close(); };
}
