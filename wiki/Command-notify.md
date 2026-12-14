# Command: `notify`

Manage **pipeline notifications**. FriendChip can push a message after every stage completes —
useful for long unattended runs. This command verifies and sets up that integration.

## When to use it

- First-time setup of a backend (Telegram, Discord or email), and checking it delivers before a
  long unattended run.
- Sending the movies a full `movies` run queued for Telegram, or one position's growth-rate or
  interface movie.
- On a cluster, the per-stage summary of an array stage, which the generated SLURM scripts run for
  you ([[Command generate-slurm]]).

## Do this

1. Pick the services and fill in their settings in `notifications` (the webapp's
   Notifications page; *Choosing a backend* below), and turn each one's enable switch on.
2. For Telegram, message your bot once, then run `notify discover` to learn the chat ID.
3. Run `notify test` and read its outcome (below).
4. After a full `movies` run, run `notify send` to post the queued movies.

```bash
pixi run -e bioio friendchip notify discover
pixi run -e bioio friendchip notify test --config <exp>/friendchip_config.json
pixi run -e bioio friendchip notify send --config <exp>/friendchip_config.json
```

Has four subcommands (`discover`, `test`, `array-summary`, `send`); one is required.

## How to judge

`notify test` names one of three outcomes:

- **sent**, naming the backend it went through;
- **disabled**: the backend is off, or `backend` is `none`; nothing was sent, exit 0;
- **enabled but unconfigured**: it names what is missing (a chat ID or bot token, a webhook URL,
  an SMTP host, a From address, a recipient, …) and exits **1**. Fill it in and test again. An SMTP
  username without a password is the one exception: that mail is still sent, without a login.

"Sent" means only that the message was handed to the backend, so when every selected backend can
send, live checks follow and ask the real endpoint. A **failure** (the backend cannot deliver)
exits 1; an **advisory** (for example per-experiment topics or threads cannot take effect here, so
messages go to the chat or channel itself) does not: messages still arrive (*`notify test`* below).

## Next step

Run the pipeline: each stage's message arrives in the experiment's own thread
([[Guide Process a New Experiment]]). On a cluster, see [[Command generate-slurm]] → *Notifications*.

## Reference

### What a notification holds

**Which figures are attached.** Only `growth_analysis` attaches any: its headline figure, the
whole chamber's signed mean growth rate per level, `growth_rates_all_windows_whole_chamber[_<split>].png`,
one per split (three on a three-split experiment). Every other stage sends its text message
alone. One reanalysis of a 20-position, 3-split experiment used to attach 256 figures in 29
albums, because each stage attached every figure it drew. A figure the runner itself marked as
carrying no result (a *Not applicable* placeholder, a dose view whose every fit was refused, a line
at zero) is never attached. Every figure stays on disk and is still listed under `key_plots` in the
stage report (`<experiment>/.friendchip/reports/<stage>.json`); there is no setting for this.

**Which movies are sent.** Only the movies of the [[Command movies and single-track-movie]]
side tool: every movie a full run of it wrote (`Movies/PosNN_<range>.mp4`, one per position over the
whole timelapse, or the one `multipanel_<range>.mp4` with the multipanel layout; a `--test` run
queues nothing), and only to Telegram. They are queued only when Telegram is selected, enabled and
has its bot token and chat ID in the process that ran the movies. The stage never uploads them: it
queues them, and `notify send` (below) posts them as albums. Growth-rate and interface movies go
out only when you ask for one position's (`notify send --position PosNN --kind growth|interface`).

**What a message contains.** Each stage message has the same parts on every service, in this
order:

1. A header, `FriendChip — <stage>`, followed by ` — <experiment name>` when `experiment.name` is
   set.
2. A status line, ✅ *Succeeded* (the stage returned 0) or ❌ *Failed*.
3. The stage's own one-paragraph message.
4. When the stage supplies them, a **Parameters** list (the settings it ran with) and an **Output**
   list (where it wrote).

Telegram renders this as HTML, Discord as Markdown and email as plain text. An email's subject is
`[FriendChip] <thread name> — <stage>[ — <experiment name>]: <status>`, where the thread name is
the source file's name without its extension (else `experiment.name`, else the experiment
directory's name), the name the per-experiment thread gets too. A new per-experiment thread opens with a one-time
**New experiment** message listing whichever of these are set: Name, Source file, Directory,
Positions (the first ten, then `…`), Channels, Frames. It ends with the time in UTC. By email this
is the thread's first mail, with the subject `[FriendChip] <thread name> — new experiment`.
`notify test` sends an ordinary stage message for a stage called `test`, whose text is
*FriendChip notification test — pipeline is ready.*

### Choosing a backend

`notifications.backend` selects the service — or **services**. It takes a single name,
**`telegram`** (the default), **`discord`**, **`email`**, **`none`**, *or a list*:

```json
"backend": ["telegram", "email"]
```

Every named service that is also enabled sends, so a run can notify a chat *and* an institutional
mailbox. That is not a luxury: email works from a cluster and often not from a workstation, while a
chat webhook is the reverse, and one config has to cover both.

Each backend keeps its own credentials and its own enable switch, so switching between them never
loses either, and selecting a backend does not by itself start sending — the matching
`telegram_enabled` / `discord_enabled` / `email_enabled` flag still has to be on. By default,
Telegram is both selected and enabled, so until its bot token and chat ID are set every run logs
one warning that Telegram is enabled but not configured; Discord and email stay off until
their switch is turned on. In the webapp the
services are **tick boxes**, not a dropdown; untick all three to turn notifications off (the page
saves `"none"`).

Two rules the fan-out keeps:

- **One service failing never suppresses the others.** Each send is attempted independently, so a
  dead relay cannot silence a working chat.
- **`none` anywhere in the list means off.** Reading it as one option among several would let a
  stale entry re-enable a service you deliberately switched off.
- **An empty list means off too.** `"backend": []` selects nothing; only a missing, `null` or
  blank `backend` falls back to the default, `telegram`.

| | Telegram | Discord | Email (SMTP) |
|---|---|---|---|
| **Setup** | BotFather → create bot → add it to the chat → find the chat ID (`notify discover`) | Right-click a channel → Integrations → New Webhook → Copy Webhook URL | Your institution's relay host, a From address it will originate, and a recipient |
| **Credential** | Bot token + chat ID | Webhook URL (a **bearer credential** — treat it like a token) | Often **none** — many internal relays accept unauthenticated submission from internal hosts |
| **If it leaks** | The bot can read updates from, post into, and leave every chat it is in | Whoever has it can post into that one channel | Nothing to leak when the relay needs no credential |
| **Per-experiment threads** | Forum topics, wherever Telegram lets the bot create one: a supergroup with Topics where the bot has the *Manage Topics* right, or a private chat with the bot if Telegram accepts topics there (topic mode, set in BotFather). Where Telegram refuses, messages go to the chat itself | Forum posts; the webhook must be on a **forum or media channel** | RFC 5322 threading — one root `Message-ID` per experiment, referenced by every stage mail |
| **Message limit** | 4096 chars | 2000 chars (FriendChip splits longer messages) | No practical limit |
| **Attachments** | 10 per media group, 50 MB | 10 per message, 25 MB by default | Whatever fits `email_max_attachment_mb` (default 20 MB **total**) |

**Where the data ends up is the real difference.** Neither chat service is end-to-end encrypted, and
both mean experiment names and unpublished figures sit on a third party's servers; choosing Discord
over Telegram changes the jurisdiction, not the exposure. An institutional relay is the only one of
the three where the payload **never leaves the institution** — that is the whole reason the email
backend exists.

It is *not* about reachability. Outbound HTTPS from cluster compute nodes often works (on one
cluster `api.telegram.org` answered 302 and `discord.com` 200 from inside a job), so chat
notifications can reach out from SLURM jobs. Pick email for confidentiality, not because the others cannot get out.

#### Where each credential and address is read from

All in the `notifications` section, and on the webapp's **Notifications** page. A key ending in
`_env` holds the **name** of an environment variable, never its value, so the secret itself stays
out of the config file:

| Key | Default | Effect |
|---|---|---|
| `notifications.backend` | `"telegram"` | The service or list of services (above) |
| `notifications.telegram_enabled` | `true` | Telegram's switch |
| `notifications.telegram_topics` | `true` | One forum topic per experiment, where Telegram allows one (below) |
| `notifications.discord_enabled` | `false` | Discord's switch |
| `notifications.discord_threads` | `true` | One forum post per experiment; needs the webhook on a forum or media channel |
| `notifications.email_enabled` | `false` | Email's switch |
| `notifications.email_transport` | `"smtp"` | `smtp` (a socket to `smtp_host`) or `sendmail` (the local binary at `sendmail_path`, default `/usr/sbin/sendmail`) |
| `notifications.smtp_host` | `null` | The relay's hostname. Email over `smtp` sends nothing without one |
| `notifications.smtp_port` | `587` | See the port line under *Email setup* |
| `notifications.smtp_starttls` | `true` | Upgrade to TLS with STARTTLS; ignored on port 465. `false` is honoured as written |
| `notifications.email_from` | `null` | The From address. Email sends nothing without one; it must be an address the relay will originate |
| `notifications.telegram_bot_token_env` | `FRIENDCHIP_TELEGRAM_TOKEN` | Variable holding the bot token. There is no key for the token itself |
| `notifications.telegram_chat_id_env` | `FRIENDCHIP_TELEGRAM_CHAT_ID` | Variable holding the chat ID, read when `notifications.telegram_chat_id` is blank. A chat ID written into `telegram_chat_id` wins over the variable |
| `notifications.discord_webhook_url_env` | `FRIENDCHIP_DISCORD_WEBHOOK` | Variable holding the webhook URL, read when `notifications.discord_webhook_url` is blank. The recommended place for it |
| `notifications.discord_webhook_url` | `null` | The webhook URL written into the config itself, in plaintext; when set it wins over the variable. Anyone who can read the config can post to the channel |
| `notifications.email_to` | `null` | The recipients: a list, or one string of addresses separated by commas or semicolons (`"a@example.org, Name <b@example.org>"`). Email sends nothing without one |
| `notifications.smtp_user_env` | `FRIENDCHIP_SMTP_USER` | Variable holding the SMTP username. Unset or empty = the relay is used without a login |
| `notifications.smtp_password_env` | `FRIENDCHIP_SMTP_PASSWORD` | Variable holding the SMTP password. Under `email_transport: smtp`, a username without a password is a configuration problem that does not stop the mail: it is sent without a login, so a relay that accepts unauthenticated submission delivers it and one that requires a login refuses it. A run warns once and `notify test` says the same, both naming the variable to set; `notify test` then exits on its live check of the relay (0 if the relay accepts the recipient without a login, 1 if it refuses). `email_transport: sendmail` uses no login, so a username there is not reported |
| `notifications.email_threads` | `true` | Thread an experiment's mails together: one root `Message-ID` per experiment and recipient list is kept in `<experiment>/.friendchip/email_thread.json`, and every stage mail refers to it. Off, each mail stands alone |

#### Email setup, in full

**1. Ask IT for three things** — the relay's hostname, whether it accepts unauthenticated submission
from your machines, and a From address it is willing to **originate**. The third one matters more
than it looks: see the SPF/DMARC note below.

**2. Pick a transport.** `notifications.email_transport` is **`smtp`** (open a socket to a relay
you name) or **`sendmail`** (pipe the message to the machine's own MTA binary — no host, no port, no
credential).

**Choose `sendmail` when a relay refuses to relay for you, which is common.** On one cluster, for
example, the login node's Postfix answered `454 4.7.1 Relay access denied` to a socket client
for *every* envelope sender tried, including the user's own address — so no value of `email_from`
made SMTP work there. Yet SLURM's own job mail arrives, because `slurmctld` does not open a socket:
it calls `/usr/bin/mail` → `/usr/sbin/sendmail`, and **local pipe submission bypasses the relay
restrictions entirely**. Sending through `sendmail -t -i` from a compute node was confirmed
delivered, with the `From:` header intact.

Note what `sendmail` does *not* control: the **envelope** sender is set by the binary to the
invoking Unix user, and SPF/DMARC is evaluated against that, not against the `From:` header.

**3. Fill in the settings.** In the webapp's **Notifications** tab tick **Email** among the services
and tick *Enable email notifications*; or in the config:

```json
"notifications": {
  "backend": "email",
  "email_enabled": true,
  "email_to": "you@your-institution.example",
  "email_from": "friendchip@your-institution.example",
  "email_transport": "smtp",
  "smtp_host": "smtp.your-institution.example",
  "smtp_port": 587,
  "smtp_starttls": true
}
```

With `"email_transport": "sendmail"` none of `smtp_host` / `smtp_port` / `smtp_starttls` /
`smtp_ca_bundle` apply, and
`sendmail_path` (default `/usr/sbin/sendmail`) is the only extra setting.

Port **587** is submission with STARTTLS, **465** is implicit TLS (the STARTTLS flag is ignored
there — 465 is implicit by IANA assignment), **25** is a plain internal relay. On any port but 465,
`smtp_starttls` (on by default) makes FriendChip ask for STARTTLS, and against a relay that does not offer
it the send fails, so nothing is sent: a plain relay on port 25 needs `"smtp_starttls": false`.

**TLS authenticates the relay.** Both TLS paths verify the certificate chain *and* the hostname, so
an encrypted session also proves who is on the other end. That is not Python's own SMTP default —
`smtplib` builds an unverified context when handed none, which encrypts to whoever answers and
checks neither. If your relay presents a certificate from a private institutional CA, name the PEM
bundle:

```json
"smtp_ca_bundle": "/etc/ssl/certs/institution-ca.pem"
```

Blank (the default) uses the system trust store. There is deliberately **no** switch to skip the
check: naming the CA is the supported way through, and it still authenticates.

**4. Only if the relay wants credentials**, set them in the environment — never in the config:

```sh
export FRIENDCHIP_SMTP_USER='...'
export FRIENDCHIP_SMTP_PASSWORD='...'
```

There is no config field for an SMTP password and no webapp control that would write one, on
purpose: the config travels with a copied experiment directory.

**5. Send a test, then go and look in the mailbox.**

```sh
friendchip notify test --config <experiment>/friendchip_config.json
```

**The trap: silent spam-filing.** A relay answering `250` has accepted the message for *submission*;
that is not delivery. If the From address is one the relay will not originate — your personal
address, say, sent from a compute node whose reverse DNS does not match — it is an SPF/DMARC
failure, and those do not bounce. The receiving side files the mail as spam or drops it, silently,
and nothing here can see that. This is why `notify test` reports success **and then tells you to
check the mailbox anyway**. If it is not there, change `email_from`.

#### Discord setup, in full

There is no bot, no token and no discovery step — the webhook URL is the destination.

**Step 0 — decide whether you want one thread per experiment.** If you do, the webhook has to live
on a **forum channel**, and that decision has to be made *before* you create the channel: a forum
channel is a distinct channel **type**, chosen when the channel is created, and an ordinary text
channel **cannot be converted into one**. This is the step people miss, because everything else
about the setup is identical either way and a text-channel webhook still works — it just quietly
puts every experiment in one flat stream.

| | Forum channel | Text channel |
|---|---|---|
| Per-experiment threads | ✅ one post per experiment | ❌ everything in one stream |
| Setup | create a new channel of type *Forum* | any channel you already have |
| What FriendChip does | creates a forum post named after the experiment | posts to the channel root |

**1. Create the forum channel** (skip if you are happy with a flat stream, or already have one).
In Discord: **`+` next to a category** — or the **server-name dropdown → Create Channel** — then
set **Channel Type** to **Forum**, name it (e.g. `friendchip`), and create it. You can tell a forum
channel apart at a glance: it shows a list of **Posts** with a **New Post** button instead of a
message box at the bottom. If *Forum* is not offered in the channel-type list, your server needs
Community mode first (**Server Settings → Enable Community**).

**2. Create the webhook on that channel.** Hover the channel → **⚙ Edit Channel → Integrations →
Webhooks → New Webhook**. Give it a name (this is the name messages appear under — e.g.
*FriendChip notifications*), then **Copy Webhook URL**.

**3. Export it.**

```bash
export FRIENDCHIP_DISCORD_WEBHOOK='https://discord.com/api/webhooks/…'
```

Put it in `~/.zshrc`, or in a `chmod 600 ~/.secrets` sourced from there. A webhook URL is a
**bearer credential** — anyone holding it can post into that channel — so prefer this over writing
it into the experiment config, where it is stored in plaintext and travels with any copy of the
directory.

**4. Select the backend.** In the webapp's **Notifications** tab tick **Discord** under *Services*,
tick *Enable Discord notifications*, and leave *Per-experiment forum threads* on. Equivalently, in the
config:

```json
"notifications": {
  "backend": "discord",
  "discord_enabled": true,
  "discord_threads": true
}
```

**5. Verify.**

```bash
pixi run -e bioio friendchip notify test --config <exp>/friendchip_config.json
```

A test message should appear. On a forum channel the **first** stage of a given experiment creates
a post named after that experiment's source file and puts an intro message in it; every later stage
lands in the same post.

#### If you already made the webhook on a text channel

Two things have to change, and the second is easy to miss:

1. Create a **forum** channel and a new webhook on it (per steps 1–2), and update
   `FRIENDCHIP_DISCORD_WEBHOOK`.
2. Delete **`<experiment>/.friendchip/discord_thread.json`** for any experiment that already ran.
   When FriendChip is told a channel cannot host threads it *remembers* that, so it stops
   re-attempting a create that cannot succeed — which means it would keep posting to the root even
   after you fix the channel. Deleting the file clears the memory.

   (Changing the webhook URL alone is in fact enough, because the file records *which* webhook the
   decision belongs to and a different URL invalidates it. Deleting it is the reliable move if you
   are unsure.)

### `notify discover`

```bash
pixi run -e bioio friendchip notify discover
```

Prints the Telegram **chat IDs** from your bot's recent updates. Requires the
`FRIENDCHIP_TELEGRAM_TOKEN` environment variable (your bot token). `discover` always reads that
variable, even when `notifications.telegram_bot_token_env` names another one for sending, so with a
renamed variable it says *Bot token not found*; set `FRIENDCHIP_TELEGRAM_TOKEN` for the discovery
step. Use the printed chat ID to fill in
`notifications.telegram_chat_id` in the config (or set `FRIENDCHIP_TELEGRAM_CHAT_ID`).

**Telegram only.** Neither of the other backends has a chat ID to discover — a Discord webhook URL
and an SMTP recipient list *are* the destination — so under any other backend this says so and exits
0 rather than printing an empty result you would read as a broken setup.

| Flag | Type | What it does |
|---|---|---|
| `--config <path>` | path | Config whose `notifications.backend` decides whether discovery applies (defaults to `friendchip_config.json` in the directory `friendchip` runs in; under `pixi run` that is the FriendChip checkout, see [[CLI Common Flags]]). |

**When to use:** first-time Telegram setup — you message your bot once, then run `discover` to learn
the chat ID FriendChip should send to.

### `notify test`

```bash
pixi run -e bioio friendchip notify test --config <exp>/friendchip_config.json
```

Sends a **test notification through the configured backend**, so you can confirm the credentials and
(optionally) the thread routing all work before relying on it during a run.

It distinguishes three outcomes rather than always claiming success:

- **sent** — names the backend it went through;
- **disabled** — the backend is off, or `backend` is `none`; nothing was sent, exit 0;
- **enabled but unconfigured** — Telegram with no chat ID or bot token; Discord with no webhook
  URL; email with no SMTP host (`smtp`), no executable MTA binary (`sendmail`), no From address, no
  recipient, or an SMTP username but no password. Exit **1**, naming what is missing.
  Notifications never raise by contract, so without this check the command would report "sent"
  for a message that was silently dropped. The one exception is the SMTP username without a
  password (`email_transport: smtp` only): that test mail is still sent, without a login, and the
  command says so, naming the password variable. It does not exit there: the live checks below
  run, and the exit code is their result, **0** if the relay accepts the sender and recipient
  without a login and **1** if it refuses.

| Flag | Type | What it does |
|---|---|---|
| `--config <path>` | path | Config providing the notification settings (defaults to `friendchip_config.json` in the directory `friendchip` runs in; under `pixi run` that is the FriendChip checkout, see [[CLI Common Flags]]). |

**When to use:** right after filling in the config, to verify end-to-end delivery.

#### It also asks the real endpoint, not just our own payload

**Sending is not evidence.** The send path never raises by contract, so "sent" means only that the
message was handed to the backend. Every HTTP backend is unit-tested by patching `urlopen`, which
verifies the request we *build* and never the request the other end will *accept* — and the
difference is not academic: a Discord backend can pass every unit test, `ruff`, `ty` and the full
suite while failing **100% of real requests**, because Discord sits behind Cloudflare and Cloudflare
rejects a default library User-Agent with `403, error code: 1010` before the API sees the call. A
mock cannot see that, because a mock is not Cloudflare.

So `notify test` follows the send with live checks that assert on the **response**. They run only
when every selected, enabled backend can send: if any one is *enabled but unconfigured* (above),
the command exits 1 straight after the send, and even a correctly configured backend beside it gets
its *sent* line but no live check. Fix the missing setting first, then run it again. An SMTP
username without a password does not stop them: that mail is sent, so the relay is asked.

| Backend | What is checked live |
|---|---|
| Telegram | `getMe` (the token is real and names the bot), `getChat` (the chat exists and the bot can see it), and whether per-experiment topics will actually work here |
| Discord | a GET on the webhook (it exists, names its channel, and is an *Incoming* webhook — this is the exact request Cloudflare was refusing), plus the runtime's own cached thread verdict |
| Email (SMTP) | the relay is reachable, its **certificate verifies** (chain and hostname), STARTTLS/auth succeed, and `MAIL FROM` + `RCPT TO` **without `DATA`** — the relay commits to an answer on the envelope while nothing is delivered |
| Email (sendmail) | the binary is present; a local pipe has no conversation to have |

Findings come in two severities, and the distinction matters:

- **Failures** — the backend cannot deliver. Exit **1**.
- **Advisories** — worth saying, not a fault. A Telegram group that is not a forum, or a webhook on a plain
  text channel, means `telegram_topics` / `discord_threads` cannot take effect and every experiment
  posts to the chat/channel root. Messages still arrive, so this does not fail the command: a check
  that cries wolf is how the real one gets waved away.

**A bot DM is a supported setup, not a fault.** FriendChip does not decide from the chat type
whether topics work: at run time it asks Telegram to create the experiment's topic in whatever chat
it has. If Telegram creates one (in a private chat this needs topic mode, set for the bot in
BotFather), the DM gets one topic per experiment. If Telegram refuses, stage messages go to the
conversation itself. The probe cannot try a create, so it reads only what `getChat` reports: a
chat Telegram reports as a forum passes as one, and any other private chat is reported as having no
topics, without an advisory, because messages still arrive there. It raises an advisory only for a
group or supergroup that *could* host topics and does not — the one case where your config and the
outcome genuinely disagree.

**What a webhook cannot tell you, for Discord:** whether its channel can host per-experiment
threads. The webhook object carries no channel type, and a webhook token cannot fetch one. So the probe
reports the verdict FriendChip's runtime already measured — it finds out by trying, and caches the
answer in `.friendchip/discord_thread.json` — rather than predicting it. If no attempt has been made
yet it says so, instead of guessing. (The webhook's own `type` field describes the webhook, not its
channel, so it cannot be read as the channel's type.)

**What no local check can tell you, for email:** a relay's `250` acknowledges *submission*, not
delivery. A `From` address the relay will not originate fails SPF/DMARC at the receiving end,
silently, with no bounce. The command says so rather than implying otherwise.

> **Why this lives in `notify test` and not in a script or the test suite.** It cannot be a unit
> test — the suite must stay hermetic, fast, and runnable offline and on a CI runner that installs
> `bioio` only; the precedent is `check-hdf5-roundtrip`, which is a script for the same reason. But a
> check nobody remembers to run is no check at all, and `notify test` is already the command you reach for when you want to know whether
> notifications work. One obvious command beats a second script.

### `notify array-summary`

```bash
friendchip notify array-summary --config <exp>/friendchip_config.json \
    --stage segmentation --job-id 1483226
```

Sends **one** notification summarising a finished SLURM array stage. You do not normally run this
yourself — `generate-slurm` queues it automatically as a small reporter job per array stage, with
`--dependency=afterany:<array job id>`, and the generated `slurm_stage.sh` invokes it.

It exists because the ordinary per-stage notification fires **once per process**, which on a
workstation is once per stage and under an array is once per *task*. It also could not be answered by
any single task: a task knows its own position's outcome and nothing about its siblings. The reporter
runs after the whole array and reads SLURM's own accounting (`sacct`), so it can say *"segmentation:
20/20 task(s) OK"*, or name the tasks that did not complete, each with its state (the first ten,
then *and N more*) —
`OUT_OF_MEMORY` and `TIMEOUT` ask for different fixes, so they are named individually rather than
pooled as "failed".

`sacct` rather than FriendChip's own stage reports, for one reason that decides it: **a task the OOM
killer stopped writes no report**, and that is exactly the run you want a message about. It still has
a `sacct` row.

If the outcome cannot be read at all — no `sacct` on the host, accounting off, the query timing out —
the message says so, and the command exits 1. It never reports "0 tasks, all fine": a failure to
measure is not a verdict on the stage.

The reporter's own exit code reflects whether the **summary** was produced, not whether the stage
passed; a stage failure is in the message it just sent, and exiting 1 for it would make a working
reporter look broken in `squeue`.

See [[Command generate-slurm]] → *Notifications* for the surrounding mail-option split.

### `notify send`

```bash
friendchip notify send --config <exp>/friendchip_config.json            # one pass
friendchip notify send --config <exp>/friendchip_config.json --watch    # keep going (own tab)
friendchip notify send --config <exp>/friendchip_config.json --list     # what is waiting
friendchip notify send --config <exp>/friendchip_config.json --position Pos03 --kind growth
```

Uploads the movies queued in the experiment's **notification outbox** to Telegram. A movies run
sends no movie itself: twenty movies are ~0.4 GB, and an upload inside the stage would hold it (and
the shared box's next stage) for as long as the network takes. So the stage writes one small record
into `<experiment>/.friendchip/notify_outbox/` and returns at once, and this command does the
uploads. After a run, `friendchip movies` and the webapp's Movies tab say how many movies
are waiting in the outbox in total (earlier runs' unsent movies included; nothing is said when it
is empty);
`friendchip status` lists what is still waiting; `friendchip batch` runs one pass after each
experiment that queued something.

| Flag | Default | What it does |
|---|---|---|
| `--watch` | off | Keep running, sending whatever is queued every `--interval` seconds. Stop it with Ctrl-C. |
| `--interval <s>` | 60 | Seconds between passes with `--watch`; anything under 5 waits 5. |
| `--list` | off | List what is waiting; send nothing. |
| `--position PosNN` | — | Queue this position's movies first, then send. Matched against the `PosNN` that starts each movie's file name, ignoring case but not zero-padding: `pos03` finds `Pos03_…mp4`, `Pos3` does not. |
| `--kind raw\|growth\|interface` | `raw` | With `--position`: the raw movie (`Movies/`), the growth-rate movies (`whole_chamber/movies/`) or the interface movies (`interface*_<R>um/movies/`), every split. |

**What arrives.** The stage's message first, then the movies as albums of up to ten (twenty
positions = two parts, *part 1/2*). Each album is posted at once with a still frame of every movie
as a placeholder captioned *uploading…*; as each upload finishes, in any order and at any time, the
placeholder is swapped for the movie and the album's caption counts down (*3 of 10 pending* →
*all 10 done*). If Telegram refuses a swap, that movie is sent as a reply to its album instead.

**Large movies.** The Bot API takes uploads of up to 50 MB. A movie over 48 MB goes **full size**
over MTProto when you have set that up (next section); otherwise it is re-encoded into a smaller
copy for the phone (CPU, two threads, never the GPU encoder), and the full file stays on disk; a
movie that still does not fit is named in its caption by its path.

#### Full-size large movies (optional, MTProto)

Telegram's own protocol, MTProto, takes uploads of up to 2 GB from a bot. `notify send` uses it for a
movie over 48 MB when all of these hold, and otherwise shrinks it as above:

1. **Telethon and cryptg are installed.** They are in the `bioio` environment; nothing else imports
   them.
2. **Your own `api_id` and `api_hash` are in the environment.** Log in at
   [my.telegram.org](https://my.telegram.org) with your phone number → *API development tools* →
   create an application (any name and short name; platform *Other*). It shows an **App api_id** (a
   number) and an **App api_hash**. They belong to *your* Telegram account: never share them, never
   put them in a config.

   ```bash
   export FRIENDCHIP_TELEGRAM_API_ID=1234567
   export FRIENDCHIP_TELEGRAM_API_HASH=0123456789abcdef0123456789abcdef
   ```

   To read them from other variables, set `notifications.telegram_api_id_env` /
   `telegram_api_hash_env` (or the webapp's *API ID env var* / *API hash env var*), like the bot
   token's `telegram_bot_token_env`.
3. **The session file is private.** MTProto logs in **as the bot** (with the bot token, never your
   phone number) and keeps that login in `~/.config/friendchip/telegram/bot<id>.session`
   (`$XDG_CONFIG_HOME/friendchip/…` if set), created mode 600 in a mode-700 directory and reused, so
   repeated logins do not hit Telegram's flood limits. A session file others can read is refused, not
   fixed (`chmod 600` it, or delete it to log in again). It is never written inside an experiment.

The upload replaces the album's placeholder exactly as the Bot API swap does, so nothing is posted
twice. Unset variables are silent; anything else that stops the route (Telethon not installed in
the checkout that sends, so run `pixi install -e bioio` there after updating; an `api_id` that is not
a number, a readable session file, a failed connection or upload) is one line
in the sender's output naming the error's type, and that pass sends its large movies shrunk. Neither
value is ever logged. Two senders share one session one at a time; the second waits up to ten
minutes, then shrinks.

> **MTProto does not use `HTTPS_PROXY`.** It connects straight to Telegram's data centres over TCP.
> On a network where `api.telegram.org` is reachable only through a proxy (some cluster nodes), the
> connection fails within a minute and that pass shrinks. Check it from the machine that runs the
> sender (on the cluster, the frontend) before relying on it.

**Nothing goes twice, and a killed sender resumes.** Progress is saved beside the record after every
call Telegram confirms, so a re-run sends only what is missing. A rate limit is waited out
(`retry_after`); a server error or a dropped connection leaves the rest queued for the next pass.
One window cannot be closed: a sender killed after Telegram accepted an album but before its ids
were saved posts that album again. One sender per experiment: a second one (say `batch`'s pass
while a `--watch` tab is running) sees the lock and leaves the work to the first.

The sender runs at low priority (`nice 10`). Credentials come from the environment as for every
notification; neither the record nor the progress file holds one. With Telegram switched off for the
experiment nothing is sent and the queue stays as it is. The sender's uploads are not counted as a
run by `batch`, `cleanup` or the concurrent-run guard.

**Exit codes and edge cases.**

- Without `--watch`, a pass exits **1** only when movies are still pending *and* either a send was stopped (a server
  error or a dropped connection) or Telegram has no bot token or chat ID. Otherwise it exits 0,
  including when Telegram is switched off for the experiment, when another sender holds the
  outbox, and with `--list`. Stopping `--watch` with Ctrl-C between passes exits 0. A missing config exits 1.
- `--position` with no movie of that kind for the position is an error, exit 1, and nothing is
  sent. An album queued with `--position` has no stage message in front of it, only the album.
- Queuing the same movies of the same kind again does not add a second album while the first
  still has something pending: an album nothing has been posted from yet is replaced, and one
  part-way up is kept and finished. Once an album is done, queuing the same movies sends them
  again.
- A movie deleted before its album goes out is marked *missing*, and its caption says the file is
  gone and gives its path.
- An experiment worked on in a local copy keeps its queue through **Finish working locally**: a
  queued movie copied back to the origin is re-pointed there, one left in the working
  directory keeps its path, and a record the working directory replaced before sending is not
  left behind at the origin ([[Work Locally]]).
- The outbox holds, per album, `<key>.json` (what to send, written once; a copy carried home
  from a working directory has its movie paths re-pointed and gains `rerooted_from`),
  `<key>.state.json` (what has been sent) and a `<key>/` work directory (placeholder stills and shrunk copies, removed
  once the album is done), plus `.sender.lock` while a sender runs. A sender refreshes its lock
  after every movie, so a lock not refreshed for 15 minutes was left by a killed sender and is
  taken over.

### How notifications behave during runs

- Each experiment's stage messages route into a **per-experiment thread** (a Telegram forum topic, a
  Discord forum post, or an email conversation), named after the experiment, so multiple experiments
  don't interleave. The thread id is cached in `<source>/.friendchip/` and reused with no network
  call. Under email that id is a root `Message-ID`, minted once and sent as a short intro mail so
  every later stage replies to a message that actually exists; clients that thread on subject
  instead get the stable `[FriendChip] <experiment>` prefix.
- When a thread genuinely **cannot** exist here — Telegram refuses to create a topic in the chat, or
  the Discord webhook is on a plain text channel — FriendChip posts to the chat/channel root instead. Discord remembers
  that refusal (in `.friendchip/discord_thread.json`) and stops retrying; Telegram does not, and
  asks again to create the topic at the start and end of every stage, so for a Telegram chat that
  is not a forum turn `telegram_topics` off.
  When the thread merely could not be resolved **this time** (a network blip, a 5xx, a rate limit),
  it **skips that one message** rather than misfiling it into the root, and the next stage resolves
  it. That is what stops a run's messages from appearing in both places. A **rate limit counts as
  transient on both services** — it says nothing about whether the chat can host a thread, so it is
  never cached as a verdict.
- Notifications are **best-effort** — a flaky network never blocks or fails a stage.
- **A long stage summary is split, never truncated and never dropped.** Both chat services cap a
  message and *reject* an over-long one rather than shortening it, so a stage that lists many
  output paths is sent across several messages. Telegram caps a photo **caption** far lower than
  a message (1024 against 4096), so when the summary is too long for a caption it is sent as its
  own message first and the figures follow without one.
- **Inside a SLURM array task, the per-stage notification is suppressed.** It fires once per
  process, so an array would send one message per position — one real run was on its
  way to ~160. The per-stage summary comes from the reporter job instead
  (`notify array-summary`, above). Nothing changes on a workstation, where one process *is* the
  stage. **Thread pre-creation is suppressed there too** — it runs at stage start, so on a run
  that begins directly at an array stage every task would otherwise find no cached thread and
  create its own. The reporter job is a single process and creates it lazily.
- Credentials are read from the environment (`FRIENDCHIP_TELEGRAM_TOKEN`,
  `FRIENDCHIP_TELEGRAM_CHAT_ID`, `FRIENDCHIP_DISCORD_WEBHOOK`, `FRIENDCHIP_SMTP_USER`,
  `FRIENDCHIP_SMTP_PASSWORD`, and for full-size movies `FRIENDCHIP_TELEGRAM_API_ID` /
  `FRIENDCHIP_TELEGRAM_API_HASH`) so nothing personal need live in the committed config. A Discord webhook URL *can* be written into the config, but the webapp says it
  is stored in plaintext and travels with any copy of the experiment directory — prefer the env var.
- Discord's webhook rate limit (roughly 5 requests / 2 s) is answered with HTTP 429 and a
  `retry_after`, which FriendChip honours and retries; otherwise a plot-heavy stage would silently
  drop figures.
- **If Discord notifications stop arriving**, the distinction to check is *refused* vs *wrong
  channel*. A 401/403/404 — a revoked or mistyped webhook, or Discord's edge refusing the client —
  is logged as a warning and the message is skipped; it is deliberately **not** remembered, so
  fixing the URL is enough and no cached state has to be cleared. A 400 on thread creation means
  the webhook's channel genuinely cannot host threads (it is not a forum or media channel);
  FriendChip then posts to the channel root and records that in
  `<source>/.friendchip/discord_thread.json`. Delete that file if you later move the webhook to a
  forum channel.

Configure the details in the webapp's **Notifications** tab.

#### Email-specific behaviour

- **Attachments are budgeted, and the shortfall is named.** A relay caps the *whole message*, often
  at 10–25 MB — tighter than Telegram's 50 MB per file — and exceeding it rejects the mail along
  with its stage summary. FriendChip attaches figures up to `email_max_attachment_mb` (default 20)
  and lists the remaining ones **by path** in the body, so a plot-heavy stage still delivers its
  result. Raise the budget if your relay allows more.

  The budget is measured in **transport bytes, not file bytes**: attachments are base64-encoded,
  which costs about a third more, plus per-part headers. So a 20 MB budget admits roughly 14 MB of
  PNGs — the number to compare against your relay's cap is the budget, which is what the composed
  message is checked against before it is sent.
- **A changed recipient list starts a new thread.** Replying into a conversation whose root the new
  audience never received threads the mail against nothing they can see, so the cached root is keyed
  by recipient set.
- **No source directory means unthreaded, not broken.** There is nowhere to cache the root, so each
  mail stands alone rather than minting a new root every time.
- **`smtp_starttls: false` is honoured as written** — it is not treated as "unset".
- **A switch is `true` or `false`, without quotes.** A quoted `"false"` (or a `0`) in
  `telegram_enabled`, `telegram_topics`, `discord_enabled`, `discord_threads`, `email_enabled` or
  `email_threads` is named once in the log and read as off; it never stops a stage. A non-switch
  `smtp_starttls` is named and read as on, because off would send the login unencrypted.
- **A certificate fault is reported as its own check, not as "relay unreachable".** The relay
  answered; its certificate did not check out, and the two have different remedies. `notify test`
  names `smtp_ca_bundle` in that message rather than leaving you at the firewall.
