# Command: `generate-slurm`

Generate **SLURM array job scripts** so the pipeline can run cluster-parallel on an HPC system. It
writes `submit_slurm_array.sh` and `slurm_stage.sh` into the experiment's `paths.source_directory`
**on the machine you run it on**, pre-filled with your cluster paths and per-stage resource
requests. It submits nothing: see *Submitting* below.

```bash
pixi run -e bioio friendchip generate-slurm \
    --config <exp>/friendchip_config.json \
    --hpc-experiment-path /cluster/data/experiment \
    --hpc-repo-dir /cluster/storage/you
```

Runs in **`bioio`**.

## Flags

| Flag | Type | Default | What it does |
|---|---|---|---|
| `--config <path>` | path | `friendchip_config.json` in the directory `friendchip` runs in (under `pixi run`, the FriendChip checkout: [[CLI Common Flags]]) | Config to read existing `slurm` settings from. |
| `--hpc-experiment-path <path>` | path | from config | The experiment directory **on the cluster** (where the data lives there). Taken from one of three sources: this flag, `slurm.hpc_experiment_path`, or the share roots (*Share roots* below). |
| `--hpc-repo-dir <path>` | path | from config | The FriendChip checkout **on the cluster**. Required (here or in config). |
| `--account <name>` | string | from config (blank) | SLURM **account** to charge — the allocation/group, **not your username**. Blank submits without `--account`, so SLURM charges your default account. On one of your own jobs `sacct` shows `Account=<your-account>, User=<you>`. Where `sacctmgr` is permission-denied for ordinary users, read it off one of your own jobs — or use `scontrol show assoc_mgr flags=assoc`, which reads the same tables and is often permitted. |
| `--email <addr>` | string | none | Email for SLURM job mail. Serial jobs (setup, final) get `--mail-type ALL`; **array jobs get `FAIL` only** — see *Notifications* below. |
| `--array-concurrency <int>` | int | from config | Max array tasks to run concurrently. **It is a ceiling, not a guarantee — your QoS may cap you far below it.** On a cluster whose QoS allows your whole group **one GPU**, any value above 1 is inert for `segmentation`/`tracking`/`lineage`: tasks pend on `QOSGrpGRES` even when a GPU node is completely idle. |
| `--array-positions-per-task <int>` | int | `1` | How many positions **one array task** processes. `1` = one per task (the widest array). Raise it when array width cannot help: where the QoS gives your whole group **one GPU**, extra tasks pend on `QOSGrpGRES` while a fatter task lets the stage's own GPU planner pack the card (measured: `n_jobs≥8` → 6 concurrent positions on one V100, against 1 for a single-position task). Per-stage time limits scale with it. |
| `--cuda-module <name>` | string | from config | An environment module the **GPU jobs** (`segmentation`, `tracking`, `lineage`) load before they start their stage; setup, `denoising`, `final` and the reporter jobs do not load it. **Leave it blank unless you know you need it**, because FriendChip's pixi envs supply their own CUDA runtime. On a node with no `module` command the job skips the load and says so on stderr. `nvidia-smi` runs after the load as a diagnostic; its failure (no GPU visible, or no `nvidia-smi`) does not end the job. A `module load` that fails does not end the job either: the job says `module load <name> failed; the stage runs without it` on stderr and runs its stage, so look for that line in the job's `.err` file if a GPU stage later fails for want of the module (whether a module system reports a wrong name as a failure depends on the module system). On some clusters the login node has no `module`, and a plain `#!/bin/bash` batch script does not either; **it appears only under a login shell** (`#!/bin/bash -l`), where the `cuda/…` modules are present. So check from a login shell before concluding the cluster has no module system. An empty `CUDA_MODULE=` at submission falls back to the value baked into the script; to stop the load, blank the key and re-generate. A script older than revision 10 loads it in every job, unguarded, and a revision-10 script ends a GPU job whose load fails (the revision notes under *Two things the generated script handles for you*). |

Any flag you omit falls back to the corresponding value in the config's `slurm` section (set via the
webapp's **HPC/SLURM** tab). The command errors when it ends up with no cluster experiment path
(none of the flag, the key or the share roots gives one) or no repo dir (neither the flag nor the
key).

### The `slurm` config keys

Each is a field of the webapp's **HPC/SLURM** tab. The generated script bakes the values in, and a
few can still be overridden from the environment when you submit (last column):

| Key | Default | Effect | Override at submit |
|---|---|---|---|
| `slurm.hpc_experiment_path` | blank | `--hpc-experiment-path`; blank = derived from the share roots below | `EXPERIMENT_PATH` |
| `slurm.hpc_repo_dir` | blank | `--hpc-repo-dir`: the directory that **contains** the FriendChip checkout (see below) | `HPC_REPO_DIR` |
| `slurm.share_root_local` | blank | The share's mount point on this machine (see *Share roots* below) | — |
| `slurm.share_root_hpc` | blank | The same share's mount point on the cluster | — |
| `slurm.account` | blank | `--account` | `SLURM_ACCOUNT` |
| `slurm.email` | blank | `--email` | — |
| `slurm.cpu_partition` | `cpu` | The partition for the CPU jobs: setup, denoising and the final analysis job | `CPU_PARTITION` |
| `slurm.gpu_partition` | `gpu` | The partition for segmentation, tracking and lineage | `GPU_PARTITION` |
| `slurm.gpu_gres` | `gpu:1` | The `--gres` request of those three GPU stages, in your cluster's own spelling (some name the card type, `gpu:<type>:1`) | `SEGMENT_GRES`, `TRACK_GRES`, `LINEAGE_GRES` |
| `slurm.array_concurrency` | `2` | `--array-concurrency` | `ARRAY_CONCURRENCY` |
| `slurm.array_positions_per_task` | `1` | `--array-positions-per-task` | `POSITIONS_PER_TASK` |
| `slurm.cuda_module` | blank | `--cuda-module` | `CUDA_MODULE` |

Ask your cluster's documentation or admins for the partition names and the GRES spelling: a
wrong one makes the job pend or be refused at submission, not fail later.

**`--hpc-experiment-path` is not a staging path.** It is consumed as a directory that already exists
*as the cluster sees it*: nothing copies your data up and nothing copies results back. Do not confuse
it with the webapp's **Work locally** staging (`paths.origin_directory` / `paths.working_directory`),
which *does* move trees for you — but only between local or mounted directories via rclone, never to
a cluster over SSH.

**Check whether your data is already visible there before copying anything.** On some clusters
the microscopy share is mounted (e.g. NFS at `/cluster/storage`) on the **compute nodes**, not
merely the login node — verify it by reading the experiment tree from inside a job. Where that
holds, point this straight at the share and no transfer is needed at all; a 99 GB `Tiff/` tree
never crosses the wire. Note the login node alone proves nothing: on some clusters it carries the
mount and is not in any SLURM partition, so test from a real batch job.

**Run in place — do not copy to `$HOME` first.** It is tempting to export `Tiff/` onto the
cluster's own storage on the assumption that it is a faster mount. Check that first: on one
cluster, measured from a compute node, cluster home and the share **both** used `rsize=8192`, so the
copy cost a copy and bought nothing per-file. With job-side write access to the share (98.6 MB/s
there), masks, tracking and analysis land in the experiment directory where they belong.

What the narrow read unit does cost is real — ~26 MB/s over many small TIFFs against 95.5 MB/s
sequential — so prefer one big sequential read where a stage has the choice, and ask your admins to
remount at `rsize=1048576` if this pattern dominates your runs.

Where the data is *not* visible, stage it yourself (`rsync`/`rclone`) and point this at the copy.

**`--hpc-repo-dir` is the directory that CONTAINS the FriendChip checkout**, not the checkout
itself: the generated script builds `$HPC_REPO_DIR/FriendChip/pixi.toml`. For a checkout at
`/cluster/storage/you/FriendChip` the value is `/cluster/storage/you`. Getting it wrong surfaces late — as a
missing-manifest error inside a queued job — so the command and the webapp warn if the value ends in
`/FriendChip`.

### Share roots — submit a batch without editing a path per experiment

The point of a cluster is to queue many experiments and walk away, which a hand-edited
`hpc_experiment_path` per experiment defeats. Set the two roots instead and leave the path blank:

```json
"slurm": {
  "share_root_local": "~/share",
  "share_root_hpc":   "/cluster/storage"
}
```

One network share mounted on two machines differs **only in where it is attached** — below the mount
point the tree is byte-identical, spaces included — so swapping the prefix turns any local experiment
path into its cluster path. Every experiment then translates itself.

Which local path is translated, in order: an explicit `hpc_experiment_path` (always wins),
then **`paths.origin_directory`**, then `paths.source_directory`. The ordering matters and is easy to
get backwards: once an experiment is staged to a local working copy, `source_directory` is that copy
(`/home/you/20250101`), which no cluster can see — `origin_directory` is the breadcrumb pointing back
at the share, and it is the only value that translates.

**Finish working locally before you generate for the cluster.** While an experiment is staged, two
things are on the wrong side. The scripts land in `source_directory`, the local working copy,
which the cluster cannot see. And the cluster reads the config at the translated path, the
origin's `friendchip_config.json`, which does not hold anything you changed while staged: the
Bio2TIFF scan, the crop/stab rectangles, channel and factor bindings ([[Work Locally]]). Finish
returns the config to the origin and points `source_directory` back at it, so a `generate-slurm`
run after it writes the scripts on the share beside the config the cluster will read. Finish does
not carry scripts generated while staged.

The command prints which route produced the path, so a wrong guess is visible rather than silent:

```
HPC experiment path (translated from paths.origin_directory): /cluster/storage/…/StrainA+StrainB/20250101
```

If neither path sits under the local root, it refuses and says what it looked for rather than
inventing one.

## What the generated scripts do

- `slurm_stage.sh` — runs one stage for one array task (its `POSITIONS_PER_TASK` position(s)) in
  the correct Pixi environment. SLURM runs it; you do not.
- `submit_slurm_array.sh` — submits the whole chain, with per-stage resource vars exposed as
  `${VAR:-default}` so you can override CPU/RAM/GPU/time per stage without editing the script body.

Each stage's request, and the variable that overrides it when you submit
(`SEGMENT_MEM=96G bash submit_slurm_array.sh`):

| Job | CPUs | Memory | Time | GRES | Partition |
|---|---|---|---|---|---|
| `setup` (bio2tiff) | `SETUP_CPUS` 4 | `SETUP_MEM` 32G | `SETUP_TIME` 04:00:00 | `SETUP_GRES` none | `CPU_PARTITION` |
| `denoising`, per task | `DENOISE_CPUS` 4 | `DENOISE_MEM` 32G | `DENOISE_TIME` 04:00:00 × positions per task | `DENOISE_GRES` none | `CPU_PARTITION` |
| `segmentation`, per task | `SEGMENT_CPUS` 20 | `SEGMENT_MEM` 64G | `SEGMENT_TIME` 08:00:00 × positions per task | `SEGMENT_GRES` = `slurm.gpu_gres` | `GPU_PARTITION` |
| `tracking`, per task | `TRACK_CPUS` 20 | `TRACK_MEM` 64G | `TRACK_TIME` 08:00:00 × positions per task | `TRACK_GRES` = `slurm.gpu_gres` | `GPU_PARTITION` |
| `lineage`, per task | `LINEAGE_CPUS` 20 | `LINEAGE_MEM` 64G | `LINEAGE_TIME` 08:00:00 × positions per task | `LINEAGE_GRES` = `slurm.gpu_gres` | `GPU_PARTITION` |
| `final` (the growth analyses) | `FINAL_CPUS` 20 | `FINAL_MEM` 64G | `FINAL_TIME` 08:00:00 | `FINAL_GRES` none | `CPU_PARTITION` |
| reporter, one per array stage | 1 | `REPORT_MEM` 2G | `REPORT_TIME` 00:15:00 | none | `CPU_PARTITION` |

An array stage's default time is its per-position time multiplied by `POSITIONS_PER_TASK` at
submission, and capped at 10 days; the cap is fixed in the script, not read from your partition
(`scontrol show partition` gives its `MaxTime`). A `*_TIME` you set yourself is used as given,
never scaled. `setup` and `final` handle the whole experiment and are never scaled.

The other variables you can set when you submit (every job is submitted with `--export ALL`, so it sees them too):

| Variable | Default | What it is |
|---|---|---|
| `EXPERIMENT_PATH` | the generated cluster experiment path | Where the cluster reads `friendchip_config.json` and the data |
| `HPC_REPO_DIR` | the generated repo dir | The directory containing the FriendChip checkout; every job starts there |
| `FRIENDCHIP_MANIFEST` | `$HPC_REPO_DIR/FriendChip/pixi.toml` | The Pixi manifest the jobs run FriendChip from |
| `PIXI_BIN` | `$HOME/.pixi/bin/pixi` | The `pixi` executable on the cluster |
| `SLURM_ACCOUNT`, `CPU_PARTITION`, `GPU_PARTITION`, `ARRAY_CONCURRENCY`, `POSITIONS_PER_TASK`, `CUDA_MODULE` | the generated `slurm` values | See the config-key table above |
| `STATE_DIR` | `$EXPERIMENT_PATH/slurm_array` | Where each submission's position list and `stage_flags.sh` go |
| `LOG_DIR` | `$EXPERIMENT_PATH/slurm_logs` | Where every job's output goes |
| `SUBMISSION_ID` | the submission time and the submit script's process id | Names this submission's position list |
| `POSITIONS_FILE` | `$STATE_DIR/positions-$SUBMISSION_ID.txt` | This submission's position list; the script refuses to start if the file already exists, because queued tasks of an earlier submission may still read it |

What a submission writes under the experiment directory on the cluster:

| Path | What it holds |
|---|---|
| `slurm_array/positions-<submission id>.txt` | The positions, one per line, read from the config when you submitted. Array tasks read their slice of it when they start. Kept for diagnosis, never rewritten |
| `slurm_array/stage_flags.sh` | Whether `denoising` is submitted, decided from the config at submission (rewritten by every submission) |
| `slurm_logs/<stage>_<job id>.out`, `.err` | `setup` and `final` |
| `slurm_logs/<stage>_<array job id>_<task>.out`, `.err` | One pair per array task of `denoising`, `segmentation`, `tracking`, `lineage` |
| `slurm_logs/report_<stage>_<job id>.out`, `.err` | The per-stage reporter jobs (see *Notifications*) |

The chain is `setup` (bio2tiff) -> four per-position array stages (`denoising`, `segmentation`,
`tracking`, `lineage`) -> `final`, one serial job that runs **every** growth analysis in
dependency order: `proximity`, `growth_analysis`, then `data_quality`, whose verdict lands
before the statistics that rest on it.

**`final`'s stage list is rendered, not written into the script.** It comes from
`config.store.GROWTH_ANALYSIS_STAGE_ORDER`, the same list `run_pipeline.sh` and
`friendchip reanalyse` are built from, so a cluster run and a workstation run cover the same
analyses (thirteen today). A script generated by an older FriendChip, when there were eleven,
spelled five of them out, and the other six — `data_quality`, `growth_depth_analysis`,
`single_cell_analysis`, `interaction_model`, `lineage_selection`, `growth_radius_movies` — never
run from it. That failure is
worth knowing the shape of, because it looks like nothing: every SLURM job reports COMPLETED,
`sacct` is clean, and `.friendchip/reports/` travels with the experiment, so a previous
workstation run's reports for exactly the missing stages sit there reading green. A stage nobody
asked for cannot fail. If you have such a script, `friendchip status` names
it — re-generate.

`final` ends with the three optical-flow stages (`accessory_masks`, `optical_flow`, `growth_of`).
Each returns at once, exit 0, unless the config turns it on: `optical_flow.enabled` and
`growth_of.enabled` ([[Analysis Optical Flow]]); `accessory_masks` runs when optical flow is on and
its `mask_types` names `binary` or `shadow`. A script generated before revision 12 lists them
commented, so enabling optical flow ran nothing on the cluster: re-generate.

## Submitting

Copy or keep both scripts **side by side** wherever the login node can run them (the submit script
calls `slurm_stage.sh` from its own directory), make sure the up-to-date `friendchip_config.json`
is at the cluster experiment path, then run on the cluster **login node**:

```bash
bash submit_slurm_array.sh
```

Where `generate-slurm` ran on the share the cluster mounts, the scripts are already beside that
config. The submit script needs `sbatch` (it stops with *"sbatch not found — run this script on the
cluster login node."* elsewhere) and a `python3` on the login node's `PATH`, which reads the config.
It prints each job id, the `squeue -j …` line to watch them, and the log directory.

**The positions must already be in the config.** The script reads `positions.selected` from
`$EXPERIMENT_PATH/friendchip_config.json` when you submit, and with none it stops before
submitting anything, with *"ERROR: No positions in config — run bio2tiff first."* That holds even
though the chain's first job is `setup`, which runs bio2tiff: the array widths are fixed at
submission. The list is filled by the Bio2TIFF scan in the webapp (or `friendchip configure
--template` / `--init-only`), by saving the Bio2TIFF page's position ranges, and by a bio2tiff run.
Check it is there before you submit.

**One failed task stops everything after it.** Every stage waits on the one before with
`afterok`, which needs every task of the array to finish successfully. If one task fails, runs out
of time or is killed for memory, the later stages never start: SLURM leaves them pending with the
reason `DependencyNeverSatisfied` (some sites cancel such jobs automatically instead). The failed
stage's reporter, which waits with `afterany`, still runs and names the task that failed. To recover,
`scancel` the pending jobs, fix the cause (a larger `*_MEM` or `*_TIME` for that stage, for
example), and run `bash submit_slurm_array.sh` again. A submission always starts again from
`setup`; the stages that resume skip the work the first run finished, and
[[Command validate plan verify]]'s `friendchip plan` shows what a re-run would skip or redo.

**The array cannot be wider than your cluster allows.** SLURM refuses an array index at or above
the cluster's `MaxArraySize`, and the tasks are numbered from 1, so at most `MaxArraySize` − 1
tasks fit. The submit script reads `MaxArraySize` from `scontrol show config` when you run it and
refuses to submit when the positions need more tasks, naming the ceiling and where it came from.
When `scontrol` is not on the node or prints no value it can read, it assumes SLURM's default of
1001 (at most 1000 tasks) and says it assumed it. Raise `POSITIONS_PER_TASK` to fit.

## Notifications — why an array run does not mail per task

**SLURM mails per array TASK, not per stage.** `--mail-type ALL` on a 20-position array is
20 x (BEGIN + END) for *each* array stage — about **160 messages** for a four-stage run, which is
what a real run produced. The generated script therefore splits the mail options:

| Job | `--mail-type` | Messages per run |
|---|---|---|
| Serial (`setup`, `final`) | `ALL` | exactly one start and one end |
| Array (`denoising`, `segmentation`, `tracking`, `lineage`) | `FAIL` | one per *broken* task, none otherwise |
| Reporter | none | — |

A broken task must still speak up, which is why arrays keep `FAIL` rather than `NONE`.

**The per-stage cadence comes from a reporter job.** For each array stage the submit script queues a
tiny CPU job with `--dependency=afterany:<array job id>`. It asks SLURM's own accounting how the
array ended and sends **one** FriendChip notification for the stage — *"segmentation: 20/20 task(s)
OK"*, or a list naming the tasks that did not complete, each with its state (the first ten, then
*and N more*).

Three details that are decisions, not accidents:

- **`afterany`, not `afterok`.** The summary is most valuable exactly when a task failed, and
  `afterok` would cancel the reporter in that case.
- **It reads `sacct`, not FriendChip's own stage reports.** A task the OOM killer stopped writes no
  result to its report — and that is precisely the run you want a message about. It still has a
  `sacct` row. `friendchip status` names such a task afterwards from the stage reports: each array
  task writes its own report shard and `status` folds them per position, so a stopped task's
  positions read *not OK* (its shard holds only the start record) and a task that never started
  reads *produced NO report* (see [[Command status]], *An array stage is many processes*).
- **A failure to *measure* is reported as such.** If `sacct` is unavailable the message says the
  outcome could not be read, rather than "0 tasks, all fine".

**FriendChip's own per-stage notification is suppressed inside an array task.** It fires once per
process, and a task knows its own position's result and nothing about its nineteen siblings — a
message from one would be speaking for a scope it cannot see. (This is also why "let task 1 notify"
was rejected.) Nothing changes on a workstation, where one process *is* the stage.

**`denoising` is not submitted at all when `denoising.channels` is empty.** That empty list is the
stage's off switch and the runner honours it explicitly, so the tasks completed in ~2 seconds having
written nothing — but 20 queue entries, 20 dependency edges and 20 chances to emit a `FAIL` mail all
described work that could not happen. `segmentation` then depends on `setup` directly. The check reads
the config at *submit* time, so editing `friendchip_config.json` takes effect without regenerating
anything. Note this is **not** gated on `segmentation.use_denoised`: denoised images are an output you
may want for inspection even when segmentation reads the raw TIFFs.

## When to use it

- You're running on a shared cluster and want positions processed in parallel as
  array tasks rather than serially on one workstation.
- Generate once per experiment; re-generate if your cluster paths, account, or resource needs change.

> On the cluster, FriendChip sizes its in-process parallelism to the **SLURM allocation** (your
> `--cpus-per-task` / `--mem` / GPU slice), not the physical node — so it won't oversubscribe shared
> cores or get cgroup-OOM-killed. See the Compute section in [[Configuration and the Webapp]].

## Two things the generated script handles for you

Both show up only on some clusters and are invisible off them.

**The environment's own `libstdc++` is put ahead of the node's.** GPU compute nodes on an older
base image (Debian 10, for example) have a system `libstdc++` with no `GLIBCXX_3.4.29`; the Pixi environment ships one that
does. `import numpy` alone succeeds, but `import torch` **first** loads the system library and
numpy then binds against it and fails with

```
libstdc++.so.6: version `GLIBCXX_3.4.29' not found
```

which takes down `tracking` and `lineage` at import on every GPU job. The script's `run_friendchip`
shell function, which every stage and the reporter jobs go through, sets `LD_LIBRARY_PATH` per
environment from that environment's own `lib`. A login or utility node with a newer base image
runs the same environment fine, so this cannot be reproduced anywhere but the real partition — if you hit a `GLIBCXX` error, you are running an old generated script.

**Pixi's package cache is left where it is.** Only `MPLCONFIGDIR` is redirected to scratch. Pixi's
package store lives under `XDG_CACHE_HOME`, and pointing that at node-local scratch both defeats
the hardlinks into `.pixi/envs` and can fill a small filesystem — measured, an install with the
cache on a 20 GB tmpfs died with `ENOSPC` while `$HOME` had 61 TB free.

> **Re-generate after upgrading FriendChip — and `friendchip status` will tell you when.** The
> scripts are written into the experiment's source directory, so an existing pair keeps whatever body it was
> generated with and nothing upgrades them. A generator change fails *silently* on an old
> script: it runs, it just behaves like the version that generated it. A script from an older
> FriendChip may lack the `LD_LIBRARY_PATH` line above (every GPU stage then dies at import, on the
> real partition only); may still carry `--mail-type ALL` on its array submissions and queue no
> reporter jobs (see *Notifications*); may leave analyses out of `final` (above); and may
> hardcode one position per array task (no `array_positions_per_task`), which on a cluster that
> allows you a single GPU runs segmentation about six times slower than it needs to and says
> nothing about it. A hand-patched copy on the cluster does not survive re-generation, which is
> exactly why these fixes live in the generator.
>
> Each script therefore carries a `# FriendChip-generator-revision:` line, and `friendchip status`
> warns when it is behind, rather than relying on anyone remembering which experiments predate
> which fix.
>
> Revision 6 gives each submission its own position manifest,
> `slurm_array/positions-<timestamp>-<pid>.txt`. Array tasks read the list when they *start*, so
> a revision-5 script — which rewrote one shared `positions.txt` — let a second submission
> reassign the first one's still-queued tasks.
>
> Revision 7 runs `data_quality` after `growth_analysis` in `final`. An earlier script ran it
> before, so its verdict checked the `track_output_strack_updated.csv` a previous `growth_analysis`
> had written, or on a first run the raw tracking table.
>
> Revision 8 scales the array stages' time limits by `POSITIONS_PER_TASK` when you submit (setup
> and `final` are not scaled). An earlier script scaled them when it was generated, so
> `POSITIONS_PER_TASK=5` at submission gave each task five positions and the time limits of the
> value the script was generated with.
>
> Revision 9 runs `proximity` first in `final`. An earlier script never measures the partner
> fractions that the interface scopes select cells by.
>
> Revision 10 loads `CUDA_MODULE` in the GPU stages only, skips the load on a node with no `module`
> command, and treats `nvidia-smi` as a diagnostic. An earlier script loads it in every job and
> runs `nvidia-smi` as a command that can fail, so with `slurm.cuda_module` set, setup,
> `denoising`, `final` and the reporter jobs end at their start on a CPU node or on a node with no
> `module` command.
>
> Revision 11 warns and runs the stage when a GPU job's `module load` of `CUDA_MODULE` fails. A
> revision-10 script ends the job there, which also cancels the jobs queued behind it.

## Running the read-only commands on the login node

`status`, `validate`, `generate-slurm`, `plan`, `migrate` and `cleanup` run on the **login node**. They read
JSON, write shell scripts or remove directories; none of them needs an array library, and none of them is
worth a queue wait.

`cleanup`'s reaper is stdlib-only by design — it removes temp directories and hunts no process —
and `runners/_helpers` resolves its submodules lazily, so asking for the reaper loads no numpy, cv2,
skimage or matplotlib (about 6 ms and 52 modules).

This matters on a login node whose CPU is older than the compute nodes'. There, a command that
imports numpy dies at import with

```
RuntimeError: NumPy was built with baseline optimizations: (X86_V2) but your machine
doesn't support: (X86_V2).
```

because that CPU predates the x86-64-v2 baseline conda-forge's numpy is built against; the compute
nodes do not, so the environment is not wrong — it is built for where the work runs. The read-only
commands defer the imaging stack, so they work on any machine.

**Still needs a job:** anything that actually processes data. If you hit the `X86_V2` error on a
read-only command, you are running an older FriendChip version — the workaround is a 1-CPU / 2 GB /
10-minute job on the CPU partition.

## Reading data straight from a network share

You do not have to copy an experiment into cluster home. Set both:

```json
"paths": {
  "origin_directory": "/path/to/share/.../StrainA+StrainB/20250101",
  "source_directory": "/home/<you>/runs/20250101"
}
```

`image_source_directory` resolves to `origin_directory or source_directory`, so the raw
`.lif`/`.nd2` is streamed from the share while **every output derives from `source_directory`**.
`experiment_identity_directory` also reads the origin, so the experiment keeps its real name in
`growth_database` and in movie overlays rather than inheriting a scratch path.

That split matters because the two access patterns differ sharply. Measured on one cluster's share
from a compute node: sequential reads run at **78 MB/s** (fine — the raw acquisition is streamed
once), but small-file writes run at **93 files/s against 478 on cluster home** — 5× slower, and the
derived `Tiff/` tree is tens of thousands of small files read again by every later stage.

It also avoids an orchestration problem: with no copy step there is nothing to stage, so N
concurrent jobs are simply N configs pointing at N `source_directory` paths, with no shared state
to coordinate and no staging races.
