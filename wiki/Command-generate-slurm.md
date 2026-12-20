# Command: `generate-slurm`

Writes two scripts, `submit_slurm_array.sh` and `slurm_stage.sh`, that run the pipeline on a SLURM cluster with
the positions in parallel.

```bash
pixi run -e bioio friendchip generate-slurm \
    --config <exp>/friendchip_config.json \
    --hpc-experiment-path /cluster/data/experiment \
    --hpc-repo-dir /cluster/storage/you
```

Runs in **`bioio`**. It writes the scripts into `paths.source_directory` **on the machine you run it on**, and
submits no job. You submit (*Submitting* below).

## When to use it

- You work on a shared cluster and want its nodes to process positions in parallel.
- Run it once per experiment. Run it again when your cluster paths, account or resource needs change, and after
  an upgrade when `friendchip status` says that a script is old.

On the cluster, FriendChip sizes its work to your job's CPUs, memory and GPU, not to the whole node
([[Configuration and the Webapp]] → *The Compute section*).

## Do this

1. Find your cluster's CPU and GPU partition names, the spelling of its GPU request (GRES), and the SLURM account
   to charge. The cluster's documentation or admins have them. `sacct` shows the account of your own jobs.
2. In the webapp's **HPC/SLURM** tab, set two paths:
   - the directory on the cluster that **contains** the FriendChip checkout;
   - the experiment's path on the cluster, or the two share roots, which translate every experiment's path for you
     (*Share roots* below).
3. Check from inside a batch job that the compute nodes can read the data. The login node does not prove it.
4. If the experiment is staged to a local working copy, finish working locally first ([[Work Locally]]).
5. Check that the config lists the positions (`positions.selected`). The webapp's Bio2TIFF scan or a `bio2tiff`
   run fills it.
6. Generate the scripts:

   ```bash
   pixi run -e bioio friendchip generate-slurm --config <exp>/friendchip_config.json
   ```

7. Submit on the cluster **login node**, with both scripts side by side and the config at the cluster experiment
   path. Watch the jobs with the `squeue -j …` line it prints:

   ```bash
   bash submit_slurm_array.sh
   ```

## How to judge

| What you see | What it means | What to do |
|---|---|---|
| `HPC experiment path (<route>): <path>` | Where the path came from: `set explicitly`, `translated from paths.origin_directory` or `translated from paths.source_directory`. | Check that this is the directory the cluster sees. |
| A notification *"segmentation: 20/20 task(s) OK"* | Every task of that stage finished. | Nothing. |
| A notification that lists tasks | Those tasks did not finish. Each has its state. The later stages stay pending with `DependencyNeverSatisfied`, or the cluster cancels them. | `scancel` the pending jobs, fix the cause (often a larger `*_MEM` or `*_TIME`), and submit again. |
| `friendchip status` warns that a script is old | An earlier FriendChip generated it. | Generate the scripts again (*Edge cases* below). |

## Next step

When the `final` job has finished, check the run with [[Command status]]. Then look at the data-quality montage
([[Command montage-review]]) before you read results ([[Guide Process a New Experiment]]).

## Reference

### Flags

A flag you leave out takes its value from the config's `slurm` section.

| Flag | Default | What it does |
|---|---|---|
| `--config <path>` | `friendchip_config.json` in the directory `friendchip` runs in ([[CLI Common Flags]]) | The config to read. |
| `--hpc-experiment-path <path>` | from config, or the share roots | The experiment directory **on the cluster**. |
| `--hpc-repo-dir <path>` | from config | The directory on the cluster that **contains** the FriendChip checkout. |
| `--account <name>` | from config (blank) | The SLURM account to charge: your group's allocation, **not your username**. |
| `--email <addr>` | from config (blank) | The address for SLURM's own job mail (*Notifications* below). |
| `--array-concurrency <int>` | from config | The most array tasks that run at once. |
| `--array-positions-per-task <int>` | from config | How many positions one array task processes. |
| `--cuda-module <name>` | from config (blank) | An environment module that the GPU jobs load first (*The CUDA module* below). |

**Exit code**: 0 when both scripts are written. 1 when the config is missing or has no `source_directory`, when no
cluster experiment path or no checkout directory is set, or when a script cannot be written.

#### The `slurm` config keys

Each key is a field of the webapp's **HPC/SLURM** tab. The script holds the values from when you generated it. The
last column is the variable that replaces a value when you submit.

| Key | Default | Meaning | Replace at submission |
|---|---|---|---|
| `slurm.hpc_experiment_path` | blank | The experiment on the cluster. Blank: worked out from the share roots. | `EXPERIMENT_PATH` |
| `slurm.hpc_repo_dir` | blank | The directory that contains the FriendChip checkout. | `HPC_REPO_DIR` |
| `slurm.share_root_local` | blank | Where the share is mounted on this machine. | — |
| `slurm.share_root_hpc` | blank | Where the same share is mounted on the cluster. | — |
| `slurm.account` | blank | Blank: SLURM charges your default account. | `SLURM_ACCOUNT` |
| `slurm.email` | blank | The address for SLURM's job mail. | — |
| `slurm.cpu_partition` | `cpu` | The partition for setup, denoising and the final analysis job. | `CPU_PARTITION` |
| `slurm.gpu_partition` | `gpu` | The partition for segmentation, tracking and lineage. | `GPU_PARTITION` |
| `slurm.gpu_gres` | `gpu:1` | The `--gres` request of those three stages, in your cluster's spelling. Some clusters name the card type, `gpu:<type>:1`. | `SEGMENT_GRES`, `TRACK_GRES`, `LINEAGE_GRES` |
| `slurm.array_concurrency` | `2` | `--array-concurrency` | `ARRAY_CONCURRENCY` |
| `slurm.array_positions_per_task` | `1` | `--array-positions-per-task` | `POSITIONS_PER_TASK` |
| `slurm.cuda_module` | blank | `--cuda-module` | `CUDA_MODULE` |

A wrong partition or GRES name makes the job wait for ever, or be refused when you submit.

**The checkout's directory.** For a checkout at `/cluster/storage/you/FriendChip`, set `/cluster/storage/you`. The
script builds `$HPC_REPO_DIR/FriendChip/pixi.toml` from it. The command and the webapp warn when the value ends in
`/FriendChip`. A wrong value otherwise fails later, inside a queued job, as a missing manifest.

**The account.** `sacct` on one of your own jobs shows `Account=<your-account>, User=<you>`. If `sacctmgr` is not
permitted, `scontrol show assoc_mgr flags=assoc` often is.

**Array width, or positions per task.** Your cluster may allow your whole group only one GPU. Extra tasks then wait
with the reason `QOSGrpGRES`, even beside an idle GPU node, and a higher `array_concurrency` gains nothing. Raise
`array_positions_per_task` instead: one task with several positions lets the stage run them together on one card.

#### The CUDA module

Leave it blank unless you know that you need it. FriendChip's Pixi environments bring their own CUDA libraries.

- Only the GPU jobs (`segmentation`, `tracking`, `lineage`) load the module.
- On a node with no `module` command, the job skips the load and says so in its `.err` file.
- When the load fails, the job writes `module load <name> failed; the stage runs without it` and runs the stage.
  Look for that line if a GPU stage fails later.
- The job then runs `nvidia-smi` for information only. Its failure does not end the job.
- On some clusters `module` exists only in a login shell (`#!/bin/bash -l`). Check there before you conclude that
  the cluster has none.
- An empty `CUDA_MODULE=` at submission uses the generated value. To stop the load, blank the key and generate the
  scripts again.

### The experiment's path on the cluster

FriendChip copies no data to the cluster and no results back. The path must be a directory that the compute nodes
can already read and write.

- **Check first whether the cluster mounts your share.** If the compute nodes see it, use that path. Masks, tracks
  and analyses then land in the experiment directory, and no transfer is needed.
- **Do not copy to `$HOME` for speed without a test.** The cluster's home can be a network mount like the share.
- **If the data is not visible there**, copy it yourself (`rsync` or `rclone`) and use the path of the copy.
- The webapp's **Work locally** staging copies between local or mounted directories only, never to a cluster over
  SSH.

#### Share roots

Set the two roots once, leave `hpc_experiment_path` blank, and every experiment finds its own cluster path:

```json
"slurm": {
  "share_root_local": "~/share",
  "share_root_hpc":   "/cluster/storage"
}
```

The folders below the mount point are the same on both machines, so the command swaps the first part of the path.
It takes the first of these that applies:

1. An explicit `hpc_experiment_path`, or the flag.
2. **`paths.origin_directory`**, set while an experiment is staged to a local working copy.
3. `paths.source_directory`.

The command prints the route and the path:

```
HPC experiment path (translated from paths.origin_directory): /cluster/storage/…/StrainA+StrainB/20250101
```

If neither local path lies under the local root, the command refuses and says what it looked for.

**Finish working locally before you generate.** While an experiment is staged:

- the scripts land in the local working copy, which the cluster cannot see;
- the cluster reads the origin's `friendchip_config.json`. It lacks what you changed while staged: the Bio2TIFF
  scan, the crop and stabilisation rectangles, and the channel and factor settings.

*Finish* returns the config to the origin, but not the scripts. Run `generate-slurm` after it ([[Work Locally]]).

#### Reading raw data from the share, writing to the cluster

You can read the raw file from a share and write every output to the cluster's own storage. Set both paths in the
cluster's config:

```json
"paths": {
  "origin_directory": "/path/to/share/.../StrainA+StrainB/20250101",
  "source_directory": "/home/<you>/runs/20250101"
}
```

The raw `.lif` or `.nd2` is then read from `origin_directory`, and all outputs go to `source_directory`. The
experiment keeps the name of its origin in `growth_database` and in movie labels. This helps when the share is slow
at writing the many small files of `Tiff/`.

### What the generated scripts do

- `submit_slurm_array.sh` submits the whole chain.
- `slurm_stage.sh` runs one stage for one array task. SLURM runs it; you do not.

The chain is `setup` (bio2tiff), then four array stages (`denoising`, `segmentation`, `tracking`, `lineage`), then
`final`. `final` is one job that runs the analysis stages of [[Command reanalyse]], then `accessory_masks`,
`optical_flow` and `growth_of`.

- Those last three return at once unless the config turns them on: `optical_flow.enabled` and `growth_of.enabled`
  ([[Analysis Optical Flow]]). `accessory_masks` runs when optical flow is on and its `mask_types` names `binary`
  or `shadow`.
- `denoising` is not submitted when `denoising.channels` is empty in the config at submission. `segmentation` then
  follows `setup`. `segmentation.use_denoised` has no effect on this.

#### Resources

Set a variable when you submit to change a job's request: `SEGMENT_MEM=96G bash submit_slurm_array.sh`.

| Job | CPUs | Memory | Time | GRES | Partition |
|---|---|---|---|---|---|
| `setup` (bio2tiff) | `SETUP_CPUS` 4 | `SETUP_MEM` 32G | `SETUP_TIME` 04:00:00 | `SETUP_GRES` none | `CPU_PARTITION` |
| `denoising`, per task | `DENOISE_CPUS` 4 | `DENOISE_MEM` 32G | `DENOISE_TIME` 04:00:00 × positions per task | `DENOISE_GRES` none | `CPU_PARTITION` |
| `segmentation`, per task | `SEGMENT_CPUS` 20 | `SEGMENT_MEM` 64G | `SEGMENT_TIME` 08:00:00 × positions per task | `SEGMENT_GRES` = `slurm.gpu_gres` | `GPU_PARTITION` |
| `tracking`, per task | `TRACK_CPUS` 20 | `TRACK_MEM` 64G | `TRACK_TIME` 08:00:00 × positions per task | `TRACK_GRES` = `slurm.gpu_gres` | `GPU_PARTITION` |
| `lineage`, per task | `LINEAGE_CPUS` 20 | `LINEAGE_MEM` 64G | `LINEAGE_TIME` 08:00:00 × positions per task | `LINEAGE_GRES` = `slurm.gpu_gres` | `GPU_PARTITION` |
| `final` (the analyses) | `FINAL_CPUS` 20 | `FINAL_MEM` 64G | `FINAL_TIME` 08:00:00 | `FINAL_GRES` none | `CPU_PARTITION` |
| reporter, one per array stage | 1 | `REPORT_MEM` 2G | `REPORT_TIME` 00:15:00 | none | `CPU_PARTITION` |

- An array stage's default time is multiplied by `POSITIONS_PER_TASK` when you submit, up to 10 days. That limit is
  fixed. Your partition's own limit is the `MaxTime` in `scontrol show partition`.
- A `*_TIME` you set yourself is used as given.

#### Other variables at submission

Every job receives your environment (`--export ALL`).

| Variable | Default | What it is |
|---|---|---|
| `EXPERIMENT_PATH` | the generated path | Where the cluster reads `friendchip_config.json` and the data |
| `HPC_REPO_DIR` | the generated directory | The directory containing the FriendChip checkout. Every job starts there. |
| `FRIENDCHIP_MANIFEST` | `$HPC_REPO_DIR/FriendChip/pixi.toml` | The Pixi manifest that the jobs run FriendChip from |
| `PIXI_BIN` | `$HOME/.pixi/bin/pixi` | The `pixi` program on the cluster |
| `STATE_DIR` | `$EXPERIMENT_PATH/slurm_array` | Where the position list and `stage_flags.sh` go |
| `LOG_DIR` | `$EXPERIMENT_PATH/slurm_logs` | Where every job's output goes |
| `SUBMISSION_ID` | the submission time and the script's process id | Names this submission's position list |
| `POSITIONS_FILE` | `$STATE_DIR/positions-$SUBMISSION_ID.txt` | This submission's position list. The script refuses to start if the file exists, because queued tasks may still read it. |

`SLURM_ACCOUNT`, `CPU_PARTITION`, `GPU_PARTITION`, `ARRAY_CONCURRENCY`, `POSITIONS_PER_TASK` and `CUDA_MODULE`
replace the config keys in the table above.

#### What a submission writes

These files go under the experiment directory on the cluster:

| Path | What it holds |
|---|---|
| `slurm_array/positions-<submission id>.txt` | The positions, one per line, read from the config when you submitted. Each task reads its part when it starts. The file is kept. |
| `slurm_array/stage_flags.sh` | Whether `denoising` is submitted. Every submission rewrites it. |
| `slurm_logs/<stage>_<job id>.out`, `.err` | The output of `setup` and `final` |
| `slurm_logs/<stage>_<array job id>_<task>.out`, `.err` | One pair per task of `denoising`, `segmentation`, `tracking` and `lineage` |
| `slurm_logs/report_<stage>_<job id>.out`, `.err` | The reporter jobs (*Notifications* below) |

### Submitting

```bash
bash submit_slurm_array.sh
```

Run it on the login node. If you ran `generate-slurm` on the share that the cluster mounts, the scripts are already
beside the config. Otherwise copy both. It needs `sbatch`, and a `python3` on the `PATH` to read the config. It
prints each job id, the `squeue -j …` line and the log directory.

It stops before it submits anything in these cases:

| Message or cause | What to do |
|---|---|
| *"sbatch not found — run this script on the cluster login node."* | Run it there. |
| *"ERROR: No positions in config — run bio2tiff first."* | Fill `positions.selected`: scan the raw file in the webapp, save the Bio2TIFF page's position ranges, create the config with `friendchip configure --template` or `--init-only`, or run `bio2tiff`. The chain's own `setup` job is too late. |
| *"POSITIONS_PER_TASK must be >= 1"* | Set a positive whole number. |
| The positions need more tasks than the cluster's `MaxArraySize` allows | Raise `POSITIONS_PER_TASK`. |

At most `MaxArraySize` − 1 tasks fit. The script reads the value from `scontrol show config`. When it cannot, it
assumes SLURM's default of 1001, so at most 1000 tasks, and says so.

**One failed task stops everything after it.** Each stage starts only when every task of the one before has
finished successfully. A task that fails, runs out of time or is killed for memory leaves the later stages pending
with `DependencyNeverSatisfied`. Some clusters cancel them instead. The failed stage's reporter still runs and names
the task.

To recover, `scancel` the pending jobs, fix the cause and run `bash submit_slurm_array.sh` again. A submission
always starts from `setup`. The stages that resume skip finished work, and `friendchip plan` shows what a re-run
would do ([[Command validate plan verify]]).

### Notifications

You can get two kinds of message.

**SLURM's own mail**, when an email is set. SLURM mails per task, so the script asks for less on array jobs:

| Job | `--mail-type` | Messages per run |
|---|---|---|
| `setup`, `final` | `ALL` | one start and one end each |
| `denoising`, `segmentation`, `tracking`, `lineage` | `FAIL` | one per broken task |
| reporter | none | — |

**FriendChip's notification**, when a service is set up ([[Command notify]]). A task inside an array sends none,
because it knows only its own positions. A small reporter job per array stage sends **one** message for the whole
stage.

- The message reads *"segmentation: 20/20 task(s) OK"*, or lists the tasks that did not finish with the state of
  each: the first ten, then *and N more*.
- The reporter runs whether the stage succeeded or failed, and reads SLURM's own accounting (`sacct`). It therefore
  also names a task that was killed for memory.
- If `sacct` cannot be read, the message says that the outcome is unknown.

`friendchip status` names the same positions later from the stage reports ([[Command status]] → *An array stage is
many processes*).

### Commands you can run on the login node

`status`, `validate`, `plan`, `migrate`, `generate-slurm`, and `cleanup` without `--config` need no job, even on a
login node with an old processor. `cleanup --config`, `verify` and every stage load the imaging libraries. On an
old processor they stop with:

```
RuntimeError: NumPy was built with baseline optimizations: (X86_V2) but your machine
doesn't support: (X86_V2).
```

The installation is not broken. Run the command in a job on a compute node. For `cleanup --config`, ask for 1 CPU,
2 GB and 10 minutes on the CPU partition, and for more time on a large experiment.

## Edge cases

No upgrade changes a script you have already generated. Each carries a `# FriendChip-generator-revision:` line, and
`friendchip status` warns when it is old. To repair any row below, run `generate-slurm` again. It overwrites
changes you made to the scripts by hand.

| Script | What goes wrong |
|---|---|
| no revision line | It has the faults of every revision below. It may also submit arrays with `--mail-type ALL` and queue no reporter jobs. |
| no revision line, and GPU jobs stop with a `GLIBCXX_3.4.29` *not found* error | The script does not put the environment's own C++ library before the node's. `tracking` and `lineage` fail at their start on nodes with an older system. |
| revision 2 or older | `data_quality`, `growth_depth_analysis`, `single_cell_analysis`, `interaction_model`, `lineage_selection` and `growth_radius_movies` never run, and every job still reads COMPLETED. An earlier workstation run's reports can make them look done. |
| revision 3 or older | It runs one position per task only, which is slow where your group may use one GPU. |
| revision 4 or older | `growth_model` never runs. |
| revision 5 or older | A second submission can give the first one's queued tasks the wrong positions. |
| revision 6 or older | `data_quality` runs before `growth_analysis`, so its verdict describes the previous run's table, or the raw tracking table on a first run. |
| revision 7 or older | `POSITIONS_PER_TASK` set at submission does not lengthen the time limits. |
| revision 8 or older | `proximity` never runs, so the interface results have no partner fractions. |
| revision 9 or older | With `slurm.cuda_module` set, `setup`, `denoising`, `final` and the reporters fail at their start on a node with no `module` command or no GPU. |
| revision 10 | A failed `module load` ends the GPU job and cancels the jobs queued after it. |
| revision 11 or older | Turning optical flow on runs nothing on the cluster. |

## For maintainers

- The stage list of `final` comes from `config.store.GROWTH_ANALYSIS_STAGE_ORDER`, as for `run_pipeline.sh` and
  `friendchip reanalyse`.
- The scripts redirect only `MPLCONFIGDIR` to node-local scratch. Pixi's package cache stays in its usual place,
  because it can fill a small scratch disk.
