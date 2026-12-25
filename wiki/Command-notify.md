# Command: `notify`

Sets up and tests **pipeline notifications**: a message after every stage, by Telegram, Discord or email.

```bash
pixi run -e bioio friendchip notify discover
pixi run -e bioio friendchip notify test --config <exp>/friendchip_config.json
```

## When to use it

- You set up a service for the first time.
- You want to check that messages arrive before a long unattended run.
- On a cluster, `notify array-summary` sends one message per array stage. The generated SLURM scripts run it for
  you ([[Command generate-slurm]]).

## Do this

Notifications are off until you choose a service.

1. Choose one or more services in the webapp's **Notifications** tab (*Choosing a service* below), and turn on the
   switch of each.
2. Fill in what the service needs:
   - Telegram: create a bot with BotFather, add it to the chat, and set its token. Send the bot a message, then run
     `notify discover` to learn the chat ID.
   - Discord: create a webhook, on a **forum** channel if you want one thread per experiment (*Discord setup*
     below).
   - Email: ask IT for the mail relay and a From address (*Email setup* below).
3. Keep tokens, webhook URLs and passwords in environment variables, not in the config.
4. Run `notify test`, then look at the chat or mailbox.

## How to judge

`notify test` prints one result per service:

| What it says | What it means | What to do |
|---|---|---|
| sent | The message was handed to the service. The live checks that follow ask the service itself. | Look for the message. |
| off, or disabled (exit code 0) | No service is selected, or its switch is off. Nothing was sent. | Select it and turn its switch on. |
| enabled but not configured (exit code 1) | A setting is missing, and the message names it. | Fill it in and test again. |
| a live check failed (exit code 1) | The service cannot deliver. | Fix what the check names. |
| a live check gives a warning | Messages arrive, but not in one thread per experiment. | Nothing, unless you want threads. |

For email, always look in the mailbox and its spam folder. A relay that accepts a mail has not delivered it.

## Next step

Run the pipeline. Each stage's message arrives in the experiment's own thread
([[Guide Process a New Experiment]]). On a cluster, see [[Command generate-slurm]] → *Notifications*.

## Reference

### What a notification holds

Each stage message has the same parts on every service:

1. A header, `FriendChip — <stage>`, then the experiment's name when `experiment.name` is set.
2. ✅ *Succeeded* (the stage returned 0) or ❌ *Failed*.
3. The stage's own message.
4. When the stage supplies them, a **Parameters** list and an **Output** list.

**Figures.** Only `growth_analysis` attaches any: one per split,
`growth_rates_all_windows_whole_chamber[_<split>].png`. A figure that carries no result is not attached. Every
figure is on disk, and the stage report lists them under `key_plots`
(`<experiment>/.friendchip/reports/<stage>.json`). No setting changes this, and no movie is ever sent.

**A new experiment** opens its thread with one **New experiment** message. It lists what is known of the name, source
file, directory, positions (the first ten, then `…`), channels and frames, and ends with the time in UTC.

**The thread's name** is the source file's name without its extension, or else `experiment.name`, or else the name of
the experiment's directory. An email's subject is
`[FriendChip] <thread name> — <stage>[ — <experiment name>]: <status>`, or
`[FriendChip] <thread name> — new experiment` for the first mail.

`notify test` sends a message for a stage called `test`: *FriendChip notification test — pipeline is ready.*

### Choosing a service

| | Telegram | Discord | Email |
|---|---|---|---|
| **You need** | a bot token and a chat ID | a webhook URL | a relay host or the machine's own mailer, a From address, and a recipient |
| **If the secret leaks** | Whoever has the token can read the bot's updates, post as it, and make it leave its chats. | Whoever has the URL can post into that channel. | Many internal relays need no secret. |
| **One thread per experiment** | a forum topic, where Telegram lets the bot create one | a forum post, when the webhook is on a forum or media channel | an email conversation |
| **Message limit** | 4096 characters | 2000 characters | none in practice |
| **Attachments** | 10 per group, 50 MB | 10 per message, 25 MB by default | 20 MiB for the whole mail, set by `email_max_attachment_mb` |

**Choose by where the data may go.** Neither chat service is encrypted end to end. Experiment names and unpublished
figures are stored on a third party's servers. With an institutional relay and recipient, they stay in the
institution. Cluster compute nodes can often reach the chat services too, so test before you rule one out.

**Several services at once.** `notifications.backend` takes `telegram`, `discord`, `email`, `none` (the default) or a
list:

```json
"backend": ["telegram", "email"]
```

- Every service that is both named and switched on sends. Telegram's switch is on by default. Discord's and
  email's are off.
- If one service fails, the others still send.
- `none` anywhere in the list turns notifications off, and so does an empty list. A missing, `null` or blank
  `backend` means the default, `none`.
- In the webapp, untick all three services to turn notifications off.

#### Settings

All are in the `notifications` section and on the webapp's **Notifications** page. A key that ends in `_env` holds
the **name** of an environment variable, not its value.

| Key | Default | Effect |
|---|---|---|
| `notifications.backend` | `"none"` | The service, or the list of services |
| `notifications.telegram_enabled` | `true` | Telegram's switch |
| `notifications.telegram_topics` | `true` | One forum topic per experiment, where Telegram allows one |
| `notifications.telegram_chat_id` | `null` | The chat ID. When set, it wins over the variable below. |
| `notifications.telegram_chat_id_env` | `FRIENDCHIP_TELEGRAM_CHAT_ID` | Variable with the chat ID |
| `notifications.telegram_bot_token_env` | `FRIENDCHIP_TELEGRAM_TOKEN` | Variable with the bot token. No key holds the token itself. |
| `notifications.discord_enabled` | `false` | Discord's switch |
| `notifications.discord_threads` | `true` | One forum post per experiment |
| `notifications.discord_webhook_url_env` | `FRIENDCHIP_DISCORD_WEBHOOK` | Variable with the webhook URL: the recommended place for it |
| `notifications.discord_webhook_url` | `null` | The URL itself, in plain text. When set, it wins over the variable. Anyone who can read the config can then post. |
| `notifications.email_enabled` | `false` | Email's switch |
| `notifications.email_transport` | `"smtp"` | `smtp` (a connection to `smtp_host`) or `sendmail` (the machine's own mailer) |
| `notifications.sendmail_path` | `/usr/sbin/sendmail` | The mailer that `sendmail` uses |
| `notifications.smtp_host` | `null` | The relay's host name. `smtp` needs one. |
| `notifications.smtp_port` | `587` | The relay's port (*Email setup* below) |
| `notifications.smtp_starttls` | `true` | Encrypt the connection with STARTTLS. Ignored on port 465. |
| `notifications.smtp_ca_bundle` | `null` | A PEM file for a relay whose certificate comes from a private authority. Blank: the system's own list. |
| `notifications.email_from` | `null` | The From address. Email needs one that the relay accepts as a sender. |
| `notifications.email_to` | `null` | The recipients: a list, or one string separated by commas or semicolons (`"a@example.org, Name <b@example.org>"`). Email needs one. |
| `notifications.smtp_user_env` | `FRIENDCHIP_SMTP_USER` | Variable with the SMTP username. Unset or empty: no login. |
| `notifications.smtp_password_env` | `FRIENDCHIP_SMTP_PASSWORD` | Variable with the SMTP password (below) |
| `notifications.email_threads` | `true` | Keep one experiment's mails in one conversation. Off: each mail stands alone. |
| `notifications.email_max_attachment_mb` | `20` | The largest a whole mail may be, in MiB, as it is sent. Encoding makes a figure about a third larger. |

**Write every switch as `true` or `false`, without quotes.** A quoted `"false"` or a `0` is named once in the log and
read as off. The exception is `smtp_starttls`, where it reads as on, because off would send the login unencrypted.

**A username without a password** does not stop the mail. FriendChip sends it without a login, and a relay that needs
a login refuses it. The run warns once, and `notify test` names the variable to set. `sendmail` uses no login.

#### Email setup

1. **Ask IT for three things**: the relay's host name, whether it accepts mail from your machines without a login,
   and a From address that it may send for.
2. **Choose the transport.** Start with `smtp`. If the relay refuses you (`454 4.7.1 Relay access denied`), use
   `sendmail`, which hands the mail to the machine's own mailer. It needs no host, port or login.
3. **Fill in the settings** in the webapp, or in the config:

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

4. **Only if the relay needs a login**, set it in the environment. No config field or webapp control holds an SMTP
   password, because the config travels with a copied experiment.

   ```sh
   export FRIENDCHIP_SMTP_USER='...'
   export FRIENDCHIP_SMTP_PASSWORD='...'
   ```

5. **Run `notify test`, then look in the mailbox.**

| Port | Use | `smtp_starttls` |
|---|---|---|
| 587 | mail submission with STARTTLS | `true` |
| 465 | encrypted from the start | ignored |
| 25 | a plain internal relay | `false` when the relay does not offer STARTTLS. Otherwise the send fails. |

**The relay's certificate is always checked**, and so is its host name. If your institution signs its own
certificates, name the PEM file. No setting skips the check:

```json
"smtp_ca_bundle": "/etc/ssl/certs/institution-ca.pem"
```

**If the mail never arrives**, the From address is the likely cause. Receiving servers check that the sender may use
that address (SPF/DMARC). They file a mail that fails as spam or drop it, and send no error back. Change
`email_from` to an address that the relay may send for. With `sendmail`, the check uses the Unix user that runs the
command, not the From header.

#### Discord setup

You need no bot and no token.

1. **Create a forum channel**, if you want one thread per experiment. Use **`+` next to a category**, or the
   **server-name dropdown → Create Channel**, and set **Channel Type** to **Forum**. A text channel cannot be
   converted into one. If *Forum* is not offered, turn on **Server Settings → Enable Community** first. On a text
   channel, all messages go into one stream.
2. **Create the webhook.** Hover over the channel → **⚙ Edit Channel → Integrations → Webhooks → New Webhook**. Name
   it, then **Copy Webhook URL**.
3. **Export it**, in `~/.zshrc` or in a `chmod 600 ~/.secrets` file that it reads. Anyone with the URL can post into
   the channel.

   ```bash
   export FRIENDCHIP_DISCORD_WEBHOOK='https://discord.com/api/webhooks/…'
   ```

4. **Select the service** in the webapp: tick **Discord**, tick *Enable Discord notifications*, and leave
   *Per-experiment forum threads* on. Or in the config:

   ```json
   "notifications": {
     "backend": "discord",
     "discord_enabled": true,
     "discord_threads": true
   }
   ```

5. **Run `notify test`.** On a forum channel, an experiment's first message creates its post. Later stages write
   into the same post.

**To move from a text channel to a forum channel**, create the forum channel and a new webhook on it, and update
`FRIENDCHIP_DISCORD_WEBHOOK`. If messages still go to the channel itself, delete
`<experiment>/.friendchip/discord_thread.json`. FriendChip records there that a webhook's channel has no threads.

### `notify discover`

Prints the Telegram chat IDs from your bot's recent updates. Copy one into `notifications.telegram_chat_id`, or set
`FRIENDCHIP_TELEGRAM_CHAT_ID`.

| Flag | What it does |
|---|---|
| `--config <path>` | The config whose `notifications.backend` is read. Default: `friendchip_config.json` in the directory `friendchip` runs in ([[CLI Common Flags]]). |

- Send your bot a message first. With no update it says so and exits with 0.
- It always reads the token from `FRIENDCHIP_TELEGRAM_TOKEN`, even when `notifications.telegram_bot_token_env` names
  another variable. Without a token, or when Telegram cannot be reached, it exits with 1.
- When the config selects another service, or `none`, it says that discovery does not apply and exits with 0. Select
  Telegram first.

### `notify test`

Sends a test message through every selected service, then asks each service whether it can deliver.

| Flag | What it does |
|---|---|
| `--config <path>` | The config with the notification settings. Default: as for `notify discover`. |

**What "not configured" can name:**

| Service | Missing |
|---|---|
| Telegram | the chat ID or the bot token |
| Discord | the webhook URL |
| Email | the SMTP host (`smtp`), a mailer it can run (`sendmail`), the From address, or a recipient |

**The live checks** run only when every selected service is configured. One that is not ends the command with exit
code 1 straight after the send.

| Service | What is checked |
|---|---|
| Telegram | The token is valid (`getMe`), the bot sees the chat (`getChat`), and whether the chat can hold topics |
| Discord | The webhook exists and names its channel, and what an earlier run learned about threads |
| Email (`smtp`) | The relay answers, its certificate is valid, encryption and login work, and it accepts the sender and recipient. No second mail is sent. |
| Email (`sendmail`) | The mailer is there |

- A **failure** means that the service cannot deliver: exit code 1. With an SMTP username and no password, the
  relay's answer decides the exit code.
- A **warning** does not change the exit code. Telegram warns of a group that could hold topics but does not. A
  private chat without topics is normal, and gives no warning.
- Discord does not tell a webhook whether its channel can hold threads. FriendChip learns it from the first stage
  message, and until then the check says that it is not known.

### `notify array-summary`

```bash
friendchip notify array-summary --config <exp>/friendchip_config.json \
    --stage segmentation --job-id 1483226
```

Sends **one** message about a finished SLURM array stage. The generated scripts run it for you, in a small reporter
job after each array stage ([[Command generate-slurm]] → *Notifications*).

| Flag | What it does |
|---|---|
| `--config <path>` | The experiment's config. |
| `--stage <stage>` | The stage the array ran. |
| `--job-id <id>` | The array's SLURM job id. |

- It reads SLURM's accounting (`sacct`). A task killed for memory is therefore named too, although it wrote no
  report.
- The message says *"segmentation: 20/20 task(s) OK"*, or names each task that did not finish with its state, such as
  `OUT_OF_MEMORY` or `TIMEOUT`: the first ten, then *and N more*.
- The exit code is 0 when the summary was made, even if the stage failed. It is 1 when the outcome cannot be read,
  and the message then says that it is unknown.

### How notifications behave during runs

- **A notification never blocks or fails a stage.**
- **Each experiment has its own thread.** FriendChip records it in `<experiment>/.friendchip/`:
  `telegram_topic.json`, `discord_thread.json` or `email_thread.json`. A new list of email recipients starts a new
  conversation.
- **Where a thread cannot exist**, messages go to the chat or channel itself. Telegram is asked again at every
  stage, so turn `telegram_topics` off for a chat without topics. A Telegram supergroup needs Topics, and the bot
  needs the *Manage Topics* right. A private chat needs topic mode, set in BotFather.
- **When the thread cannot be reached for a moment**, as after a network fault or a rate limit, that one message is
  skipped. The next stage tries again.
- **Long messages are split**, never cut. When the text is over Telegram's 1024-character caption limit, it goes
  first as its own message and the figures follow.
- **Inside a SLURM array task no message is sent.** The reporter job sends one for the whole stage.
- **Email figures over the limit** are listed by path in the mail, which is still sent. The limit counts the encoded
  mail, about a third larger than the files: 20 MiB holds roughly 14 MiB of figures. Relays often limit a whole
  mail to 10–25 MB. Raise `email_max_attachment_mb` if yours allows more.
- **Discord's rate limit** (about 5 requests in 2 seconds) is waited out, and the message is tried again.

**If Discord messages stop**, read the log:

| The log says | What happened | What to do |
|---|---|---|
| 401, 403 or 404 | The webhook was deleted or mistyped, or Discord refused the request. The message was skipped. | Correct the URL. |
| 400 when creating a thread | The channel cannot hold threads. Messages now go to the channel itself. | Nothing, or move to a forum channel (*Discord setup* above). |
