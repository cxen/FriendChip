# Work locally (rclone staging)

**Where:** webapp → *Bio2TIFF* page → **Work locally** card (optional, below the Experiment card).

Run the pipeline against a **local disk** while the experiment lives on a network share.

## The problem it actually solves

On a typical network share the *bandwidth* is fine: a bio2tiff export, which streams one large
file, can saturate a gigabit link (~110 MB/s). The problem is **per-file latency**: lineage reads
thousands of small frames and can fall to a quarter of that. Segmentation and tracking have the
same shape.

So the thing worth moving is everything FriendChip **writes**, not what it reads once.

## Why the raw image is *not* copied

Sizes of one real co-culture experiment, as an illustration:

| | |
|---|---|
| source `.lif` | **101 GiB** |
| `Tiff/` | 102 GB |
| `Segmentation_masks/` | 32 GB |
| `Tracking/` | 35 GB |
| **`Growth_rates_analysis/` (the results)** | **3.4 MB** |

Pre-copying the `.lif` would need 101 GiB + 169 GB = **270 GB** of local disk, which many
workstations do not have free. And it would buy nothing: bio2tiff already streams that file
sequentially at line rate, which is as fast as any copy could go.

So the raw image stays put and is read once over the network. Only derived data goes local.

## What comes back

The results are **megabytes**. Everything large is regenerable — `Tiff/` rebuilds from the `.lif`
in minutes. So the copy-back menu is on-by-default exactly when a tree *cannot* be
regenerated:

| Set | Default | Why |
|---|---|---|
| Analysis results (`Growth_rates_analysis/`) | **on** | every table and figure; megabytes |
| Tracking + lineage tables (`Tracking/`) | **on** | per-cell data the analyses read |
| Stage logs (`Logs/`) | **on** | the per-stage run logs; megabytes |
| Stage reports and notification state (`.friendchip/`) | **on** | the whole directory: the stage reports `friendchip status` reads, the notification thread caches (Telegram topic, Discord thread, email thread, the create lock) and the movie outbox; kilobytes, more while a queued album is part-way sent (its stills and shrunk copies) |
| Segmentation masks | off | regenerable by re-running segmentation |
| Exported TIFFs (`paths.tiff_directory`, default `Tiff/`) | off | regenerable from the raw image in minutes; ~100 GB. A TIFF directory outside the working directory was never staged and is skipped with a warning |
| Movies | off | regenerable, but slow to re-render |

Use **Dry run** first if you want to see what would move without moving it.

**Queued movies follow the copy back.** A movies run queues its movies for Telegram in
`.friendchip/notify_outbox/`, and each queued record names its movies by their full path in the
working directory. When a copy-back carries a movie to the origin (*Movies* for the raw movies,
*Analysis results* for growth and interface movies), the origin's copy of each record is
re-pointed at the copied file, so `friendchip notify send` at the origin finds it after **Finish
working locally**. A movie whose tree was not selected keeps its working-directory path: Finish
names those in its log, and they can be sent from the origin only until you delete the working
directory, so send them first (or copy them back). The working directory's own outbox is never
changed. A record that an earlier copy-back carried home and the working directory has since
replaced (a re-render before any send) is dropped from the origin when its replacement is copied
back, unless something of it was already sent.

**The same movies queued at the origin and in the working directory.** Both records are pending at
the origin once the working outbox is copied there, and a send there would post the album twice.
**Finish working locally**, with *Stage reports and notification state* selected, keeps one and
removes the other from the origin's outbox: the record something was already sent from, else the
newest. Each removal is in the log, with the record kept. Nothing is removed while the working
directory still holds its outbox (*Copy results back*, or a Finish without *Stage reports and
notification state*), because the next copy-back would carry the removed record to the origin
again; nor while `friendchip notify send` is running at the origin; nor when something was already
sent from more than one of them. The log then names the record files, and you keep one by deleting
the other's `<key>.json`, `<key>.state.json` and `<key>/` before running `friendchip notify send`.

## Copy back, or finish

Two buttons, and the difference matters.

**Copy results back** leaves the experiment staged **and leaves the working copy in place**. Use it
mid-run — to park a result on the share without giving up the local disk. It never deletes anything
locally, because a pipeline may still be reading those trees.

**Finish working locally** is the "I am done here" action, and it is the **only** thing that brings
the *config* home. It **moves** the selected trees with `rclone move`: each file is copied, checked
at the destination, and only then removed from the working directory. One exception: transfers use
`--update`, so a file the origin already holds *newer* than the working copy is not copied, and the
working copy of it is still removed. If you edited a file at the origin while staged, the origin's
version is the one that survives. It then rewrites the experiment's settings into the
origin's `friendchip_config.json` — with `source_directory` pointed back at the origin and both
staging keys cleared — and re-points FriendChip at the origin. If you opened another experiment
in the webapp while the transfer ran, Finish still writes this experiment's settings into its
origin's config but leaves the webapp on the experiment you chose.

Finish empties the copy-back trees, not the whole working directory: its
`friendchip_config.json` (which still names the origin) and the small descriptor files stay there.
Delete the directory by hand once you no longer need it.

Finish clears **only what it copied**. Anything you left unselected was never copied anywhere, so
deleting it would be data loss with no destination; those trees stay, and Finish names them in its
completion message so you can remove them yourself if you want the space. In practice that is the
regenerable half — `Tiff/`, masks, movies — which is usually most of the disk. A TIFF directory
outside the working directory (a custom `paths.tiff_directory`) was never staged, so Finish
neither moves it nor lists it.

If a copy fails, that tree is not deleted and the experiment stays staged: rclone removes a source
file only once the destination holds that file (or a newer copy of it).

The config is not part of plain copy-back for two reasons. Returning it is a *rewrite*, not a file
copy: the working config names the scratch directory as its `source_directory`, so copying it
verbatim would leave the origin pointing at a directory you are about to remove, and [INV-02]'s
guard would refuse the write anyway. And doing it unconditionally would unstage a user who is
legitimately parking results mid-run.

**Why this matters more than it sounds.** Staging moves `source_directory`, so from the moment you
stage, every config edit — the Bio2TIFF scan, your hand-picked crop/stab rectangles, channel
selection, factor bindings — is written to `<working directory>/friendchip_config.json` and nowhere
else. Delete the working directory without finishing and that work is gone; the ROIs in particular
cannot be regenerated. If a copy-back fails, Finish stops and leaves the experiment staged rather
than unstaging into a half-copied origin.

### Reading the progress bar

A copy-back is **one rclone run per tree**, not one big transfer, so the bar reports two things at
once: `2 of 6 · Tracking` is which tree, and the percentage is the whole operation — the trees
already done plus how far through the current one it is. It only ever moves forwards.

Each tree begins with a **scan** — rclone walking the tree and comparing it with the destination —
during which the total size is not yet known and no bytes have moved. That phase reads
`scanning… 812 file(s) checked`, and the check count is what tells you it is alive. On `Tiff/` over
SMB it can run for minutes, and a Finish that follows an earlier copy-back may be *entirely* scan:
every file is already at the origin, so rclone checks them all, transfers nothing, and still has
work to do removing the local copies.

## Opening the origin while it is staged

The origin keeps `paths.working_directory` — the mirror of `origin_directory`, written into the
origin's own config when you stage. Exactly one of the two is ever set.

It exists because without it the origin is **indistinguishable from an experiment that was never
started**: no `Tiff/`, no crop rectangles in the config, no stage reports, and nothing anywhere
saying why. Pointing the webapp at the origin would show what looks like an untouched experiment,
as if its settings had been lost — they are in the other directory.

Now the *Work locally* panel says so and offers **Open the working directory**, which is the same
switch the directory picker makes. `Finish working locally` clears the breadcrumb.

**Every empty control says so too.** The Bio2TIFF scan, the channel selection, the splits, the
exported TIFFs and the tracking output are all written to the *working* copy, so on a staged
origin the tabs that list them have genuinely nothing to show. Rather than a bare
"No options detected yet." / "No TIFF positions found." / "No tracking datasets found", each one
names the working directory to open — across Pipeline Settings, Movies, Bio2TIFF, Crop /
Stabilisation, the Tracking Viewer and the Lineage Cladogram. An empty control that does not
explain itself reads as a broken page, which is the same confusion the breadcrumb above exists to
prevent, one panel further in.

## How it works

Pressing *Use working directory* sets, in the experiment config:

- `paths.source_directory` → the **local working directory**. Every stage reads and writes here,
  and the config itself moves here, so [INV-02] still holds (the config lives beside the data it
  describes).
- `paths.origin_directory` → where the experiment **came from**: the share that still holds the raw
  image, and the copy-back destination.

And in the **origin's** config, which the webapp is no longer pointing at:

- `paths.working_directory` → where the work went. Exactly one of the two keys is ever set, and the
  breadcrumb is written *after* the descriptors are copied — writing it first would copy it into the
  working config and leave that config claiming both. It is also written only after the working
  config is saved: when the move is refused (the working config's `.json.old` copy cannot be
  written), the webapp stays on the origin and the origin's config names no working directory. A
  config that attempt copied into a fresh working directory is removed, so the move can be retried.

Two kinds of thing consult `origin_directory`, each through its own resolver, and both return
`source_directory` unchanged when the experiment is not staged:

- **Where the pixels are** (`image_source_directory`) — bio2tiff (and the webapp's count of raw
  files behind its expected-output estimate), the `movies` LIF-direct modes (`tiff_source` = `lif`,
  `lif_no_crop_stab`, and the frame count the Movies tab reads for them), and the frame-time record
  `growth_analysis` rebuilds from the raw files when an older export has none.
- **What the experiment is called** (`experiment_identity_directory`) — `growth_database`'s `date`
  and `strain_condition` (and therefore its `experiment_id`), the name in a movie's overlay, and the
  experiment name in a notification when neither the raw file nor `experiment.name` gives one. A
  working directory is a scratch location; it names nothing. A study's member names (date, pair,
  microscope) are read from the origin too.

Two more things read the origin: the SLURM job script's experiment path (the share path is
the one that translates to the cluster; the local working copy does not), and the webapp's
**Inspect** page and pixel-size reading, which may open files under the origin as well as under
`source_directory`.

Every *output* path continues to derive from `source_directory`, which is why no analysis stage
needed changing.

The small per-experiment descriptors (`Metadata.txt`, `samples.csv`, `strains.csv`,
`cm_concentrations.csv`) are copied to the working directory so the factor/dose machinery works
there. The origin's `friendchip_config.json` is copied only to seed a working directory that has
none; a working directory that already holds one (re-staging the same experiment) keeps it, since
that copy holds the settings made while staged.

## Choosing the working directory

**Give the *parent*.** The experiment gets its own folder inside it, named after the experiment
directory — so `/local/disk/scratch` becomes `/local/disk/scratch/20250101`. *Check* prints the
exact destination in the status line before you commit to it; *Use working directory* runs the
same check first. It asks for confirmation only when the check has warnings, and that dialog
repeats the destination.

Two experiments with the **same folder name** (the same date on two pairs, or on two microscopes)
resolve to the same destination under one parent. If that folder already holds a working config
for a *different* origin — or a config that records no origin at all — *Check* and *Use working
directory* refuse it; choose another parent for the second one. Re-staging the same experiment is
unaffected.

That is not a convenience. The pipeline writes `Tiff/`, `Segmentation_masks/`, `Tracking/` and
`friendchip_config.json` at the **top level** of whatever it is given — roughly **1.8x the raw
image** — so a shared parent is never the right destination, and two experiments staged to the same
one would collide. It also keeps the experiment identifiable: `growth_database` reads an
experiment's date and strain condition out of its path, and a directory called `work` names nothing.

Re-staging is idempotent — a path that already ends in the experiment's name is left alone, so you
never get `20250101/20250101`.

Three choices are still refused, because appending a name cannot fix them:

| Refused | Why |
|---|---|
| a filesystem root | nothing good happens at `/` |
| the experiment directory itself (reached by entering its parent) | nothing to stage |
| anything **nesting** with the experiment directory, either way | a working directory *inside* the origin writes results straight back into it, defeating the point; one *containing* the origin makes copy-back copy a tree into its own ancestor |

Everything else is a **warning**, not a refusal — including a working disk that looks too small.
You may know better than the estimate.

## Notes

- **`rclone` ships in the `bioio` environment**, so `pixi run -e bioio friendchip configure` has
  it. Running FriendChip any other way needs it on PATH
  yourself (`apt install rclone`); the section disables itself if it is missing rather than
  failing.
- **Only ever `rclone copy` or `rclone move`, never `sync`.** *Copy results back* runs
  `rclone copy`, which deletes nothing; *Finish working locally* runs `rclone move`, which deletes
  only from the working copy, each file once it is at the origin. Neither rclone command deletes
  at the origin: it is the directory holding the irreplaceable raw acquisition, and `sync` would
  delete files there to make it match. There is no flag for it and no code path that builds one.
  The one file FriendChip itself removes there is a replaced, unsent queued-movie record in
  `.friendchip/notify_outbox/` (see *Queued movies follow the copy back* above).
- Transfers use `--update`, so re-running after a failure moves only what is missing.
- The pre-flight estimates need as *raw image × 1.8* (the measured derived-data ratio) and warns if
  the working disk looks too small. It warns rather than refuses — you may know better.
- **Resume records survive the copy-back.** They fingerprint their inputs as
  `(name, size, mtime)`, and an SMB share stores a mtime in 100 ns units while local ext4 records
  full nanoseconds, so a copy-back that *preserves* mtimes still truncates every one of them.
  FriendChip compares mtimes on the share's 100 ns grid (the share truncates rather than rounds),
  so a record written in the working copy is still current once it reaches the origin, and the
  next run does not recompute work over the network.
