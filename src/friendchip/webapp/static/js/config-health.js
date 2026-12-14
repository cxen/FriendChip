/* The Config health banner's text, built from /api/config/health.
   Kept apart from app.js (which runs the page on import) so the wording can be
   executed by a test. */

/** The banner's clauses, in order; empty when there is nothing to say. */
export function configHealthBits(health) {
  const bits = [];
  // Opening the webapp already back-filled these into the file — report it as
  // something that HAPPENED, not something the user still needs to fix.
  if (health.startup_added_keys?.length) {
    const from = health.startup_written_version || "an older version";
    // "save": the copy could not be kept on open, so the first save kept it
    // and wrote the keys.
    const when = health.startup_added_on === "save" ? "your first save" : "open";
    bits.push(
      `${health.startup_added_keys.length} key(s) added to your config on ${when} ` +
      `(it was written by ${from}); previous version kept as ` +
      `friendchip_config.json.old`
    );
  }
  if (health.startup_rewrite_skipped) {
    bits.push(
      "your config file was left as it is on open, because its " +
      "friendchip_config.json.old copy could not be written " +
      `(${health.startup_rewrite_skipped}); a save is refused until that ` +
      "copy can be written"
    );
  }
  if (health.missing_keys?.length) {
    bits.push(`${health.missing_keys.length} config key(s) still missing`);
  }
  if (health.script === "missing") bits.push(`${health.script_name} absent`);
  else if (health.script === "stale") bits.push(`${health.script_name} predates current stages`);
  else if (health.script === "user_owned" && health.script_missing_stages?.length)
    bits.push(`${health.script_name} is hand-edited and left alone`);
  if (health.script_missing_stages?.length) {
    bits.push(`it would not run: ${health.script_missing_stages.join(", ")}`);
  }
  // A switch hand-edited to "true" (or 1, or "yes") is drawn as the page reads
  // it and repaired by its tab's next save, but every stage refuses it until
  // then. `value` is the stored value as JSON spells it. A
  // notification switch carries `read_as`: a sender never refuses one, it warns
  // and reads it as that.
  const quoted = health.quoted_switches || [];
  if (quoted.length) {
    const refused = quoted.filter(q => !q.read_as);
    const senders = quoted.filter(q => q.read_as);
    let line = `${quoted.length} switch(es) in your config file hold something ` +
      "other than true or false";
    if (refused.length) {
      line += ", which the stages refuse: " +
        refused.map(q => `${q.key} is ${q.value}`).join(", ");
    }
    if (senders.length) {
      line += "; the notification senders warn and read " +
        senders.map(q => `${q.key} (${q.value}) as ${q.read_as}`).join(", ");
    }
    bits.push(
      line + '; each box is drawn as the page reads it (a quoted "true" ticked, ' +
      "anything else unticked), and the next save on its own tab writes what " +
      "the box shows"
    );
  }
  return bits;
}

/** Whether the banner has anything to say. */
export function configHealthShown(health) {
  return !!(health.stale || health.quoted_switches?.length);
}

/** Whether a save can change what the banner says: it names a quoted switch,
 * which the next save of that switch's tab repairs. */
export function configHealthAwaitsASave(health) {
  return !!health?.quoted_switches?.length;
}

/** The whole banner line. */
export function configHealthText(health) {
  return `Config health (installed ${health.installed_version}) — ` +
    `${configHealthBits(health).join("; ")}.`;
}
