"""
SLURM job file generation for FriendChip pipelines.

Generates two scripts in <source_directory>/:

  submit_slurm_array.sh  — orchestrator: submits position-parallel arrays chained
                           with afterok dependencies.  Run this on the login node.
  slurm_stage.sh         — stage dispatcher: executed by SLURM for every task.
                           Handles serial stages (setup; final: the growth
                           analyses, then the optical-flow stages) and the
                           per-position array stages (denoising →
                           segmentation → tracking → lineage).

Written against a SLURM cluster with per-group QoS limits and GPU partitions; every
site-specific value (account, partitions, GRES) is a ``slurm`` config key.

Builds on the ideas of the Image Analysis Applet (A. Vaidyanathan): per-position SLURM
array jobs chained stage by stage. Written for FriendChip; see THIRD_PARTY_NOTICES.
"""
from __future__ import annotations

import os
import shlex
import subprocess
from copy import deepcopy
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from pathlib import Path
from typing import Any

from friendchip.config.store import (
    GROWTH_ANALYSIS_STAGE_ORDER,
    PIPELINE_FLOW_STAGE_ORDER,
    default_config,
    save_text_atomic,
)

ARRAY_SUBMIT_NAME = "submit_slurm_array.sh"
STAGE_SCRIPT_NAME = "slurm_stage.sh"

#: Bumped only when REGENERATION IS REQUIRED for correctness: the scripts live in
#: the experiment dir, nothing upgrades them, and every miss is silent (the run
#: works like the version that generated it). 1: per-stage LD_LIBRARY_PATH;
#: 2: mail split + reporters + denoising skip; 3: `final` list from GROWTH_ANALYSIS_STAGE_ORDER; 4: POSITIONS_PER_TASK;
#: 5: growth_model joins the `final` list — it was a CLI-private adapter,
#: so it was in no generated script and the 39-experiment rerun produced no
#: growth_model output at all. A script generated at revision 4 runs one stage
#: fewer, which is exactly the silent miss this stamp exists to surface.
#: 6: one position manifest per submission — a revision-5 script
#: rewrites the shared positions.txt, so resubmitting reassigns queued tasks.
#: 7: `data_quality` moves after `growth_analysis` — it reads the
#: `track_output_strack_updated.csv` that stage WRITES, so a revision-6 script
#: produces a QC verdict describing the previous generation of the table (or, on
#: a first pass, raw STRACK, which over-reports faults). The stage list is the
#: run, so this is exactly the silent miss the stamp exists to surface.
#: 8: array time limits derive from the RUNTIME slice. A revision-7
#: script bakes the limits in at generation time while letting
#: `POSITIONS_PER_TASK` be overridden at submission, so submitting one with
#: `POSITIONS_PER_TASK=5` gives each task five positions and the
#: single-position four/eight-hour limits — a silent TIMEOUT mid-array that
#: cancels the dependency chain, while the script's own banner claims the
#: limits were scaled. What a run REQUESTS changed, so the stamp moves.
#: 9: `proximity` joins the `final` list, first — the per-cell-frame
#: partner/own fractions the scoped growth analyses select cells by. A
#: revision-8 script never measures them, so the analyses that read them would
#: run against a table from another generation, or none.
#: 10: `CUDA_MODULE` is loaded only in the GPU stages. A revision-9
#: script loads it in EVERY job, unguarded under `set -e`, and runs `nvidia-smi`
#: as a command that can fail, so a set value ends setup, denoising, `final` and
#: the reporter jobs at their start on a CPU node (no GPU) or a node with no
#: `module` command. What a run does changed, so the stamp moves.
#: 11: a `module load "$CUDA_MODULE"` that fails on a GPU stage warns on stderr
#: and the stage runs. A revision-10 script ends the job there, which
#: costs the queued GPU slot and cancels the `afterok` chain behind it, for a
#: module the pixi envs rarely need (they carry their own CUDA runtime). What a
#: run does changed, so the stamp moves.
#: 12: the optical-flow stages (accessory_masks, optical_flow, growth_of) join
#: the end of `final`, each returning at once unless the config turns it on. A
#: revision-11 script lists them commented, so enabling optical flow in the
#: config runs nothing on the cluster.
GENERATOR_REVISION = 12

#: The line the stamp is written on. Read back by `read_generator_revision`; keep
#: the two in step or a current script reads as ancient.
_STAMP_PREFIX = "# FriendChip-generator-revision:"


def read_generator_revision(script_path: Path) -> int | None:
    """The revision a generated script was written by, or None if unstamped.

    None means "generated before stamping existed", which is strictly older than
    revision 1 — every such script predates both fixes above. It is deliberately
    NOT reported as 0: absence of a stamp and a stamp saying zero are different
    facts, and only one of them can be asserted.

    Args:
        script_path: A generated script; only its first 40 lines are searched for
            the stamp. An unreadable file reads as unstamped (None).
    """
    try:
        text = Path(script_path).read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines()[:40]:
        if line.startswith(_STAMP_PREFIX):
            # The stamp line carries a trailing human hint, so take the first
            # token rather than the rest of the line. Reading the whole tail was
            # the first version and it returned None for every CURRENT script —
            # a staleness check that calls everything stale is worth nothing.
            tail = line[len(_STAMP_PREFIX):].split()
            try:
                return int(tail[0]) if tail else None
            except ValueError:
                return None
    return None


def stale_slurm_scripts(source_dir: Path) -> list[tuple[str, int | None]]:
    """Generated scripts in *source_dir* that predate ``GENERATOR_REVISION``.

    Returns ``[(filename, revision_or_None), ...]``, empty when everything is
    current or when no scripts exist. A directory with no scripts is not stale —
    it simply is not using SLURM.

    Args:
        source_dir: The experiment's source directory, where the two generated
            scripts live.
    """
    stale: list[tuple[str, int | None]] = []
    for name in (ARRAY_SUBMIT_NAME, STAGE_SCRIPT_NAME):
        path = Path(source_dir) / name
        if not path.is_file():
            continue
        revision = read_generator_revision(path)
        if revision is None or revision < GENERATOR_REVISION:
            stale.append((name, revision))
    return stale



def default_slurm_settings() -> dict[str, Any]:
    """The ``slurm`` section's defaults: ``default_config()``'s, the one source.

    A second copy here once held keys the store did not, so the
    webapp wrote config keys that ``describe`` and the help join could not name.
    """
    return deepcopy(default_config()["slurm"])



def resolve_hpc_experiment_path(
    config: dict[str, Any], slurm_cfg: dict[str, Any]
) -> tuple[str, str]:
    """Return ``(path_on_the_cluster, how_it_was_decided)``.

    Three sources, in order:

    1. an explicit ``hpc_experiment_path`` — always wins, nothing is guessed;
    2. the share-root translation, applied to whichever local path names the
       experiment on the SHARE. That is ``paths.origin_directory`` when the
       experiment is staged to a local working copy (the "Work locally" flow
       records the share path there and blanks it on finish), else
       ``paths.source_directory``;
    3. nothing — return ``""`` and let the caller refuse.

    **Why the translation is only a prefix swap.** One network share mounted on
    two machines differs only in where it is attached: below the mount point the
    tree is byte-identical, spaces included. So a rule as small as
    ``~/share -> /cluster/storage`` converts every experiment, and a
    batch submission stops needing a hand-edited path per experiment — which was
    the whole point of running on a cluster.

    The reason for source 2's ordering is easy to get backwards: once an
    experiment is staged locally, ``source_directory`` is the LOCAL WORKING COPY
    (`/home/you/<experiment>`), which no cluster can see. ``origin_directory`` is the
    breadcrumb pointing back at the share, and it is the only value that
    translates.

    Args:
        config: The experiment config; only ``paths.origin_directory`` and
            ``paths.source_directory`` are read.
        slurm_cfg: The ``slurm`` settings (with any command-line overrides
            applied): ``hpc_experiment_path``, ``share_root_local`` and
            ``share_root_hpc`` are read; it is not modified.
    """
    explicit = str(slurm_cfg.get("hpc_experiment_path") or "").strip()
    if explicit:
        return explicit, "set explicitly"

    local_root = str(slurm_cfg.get("share_root_local") or "").strip()
    hpc_root = str(slurm_cfg.get("share_root_hpc") or "").strip()
    if not local_root or not hpc_root:
        return "", "no explicit path and no share roots configured"

    paths = config.get("paths")
    paths = paths if isinstance(paths, dict) else {}
    local_root = os.path.expanduser(local_root).rstrip("/")
    hpc_root = hpc_root.rstrip("/")

    for key in ("origin_directory", "source_directory"):
        candidate = os.path.expanduser(str(paths.get(key) or "").strip()).rstrip("/")
        if not candidate:
            continue
        if candidate == local_root or candidate.startswith(local_root + "/"):
            suffix = candidate[len(local_root):]
            return hpc_root + suffix, f"translated from paths.{key}"
    return "", (
        "no explicit path, and neither paths.origin_directory nor "
        f"paths.source_directory sits under {local_root!r}"
    )


def hpc_repo_dir_warning(repo_dir: str) -> str | None:
    """Say so when ``hpc_repo_dir`` names the checkout instead of its parent.

    The generated scripts build ``$HPC_REPO_DIR/FriendChip/pixi.toml``, so a repo
    directory ending in ``/FriendChip`` points one level too deep. It is the single
    most likely way to get the setting wrong, and it fails only later, inside a
    queued job, as a missing manifest. The command and the webapp both warn
    through this function, so they say the same thing.

    Args:
        repo_dir: The ``slurm.hpc_repo_dir`` value; a trailing slash is ignored.

    Returns:
        The warning text, or None when the directory does not end in
        ``/FriendChip``.
    """
    repo_dir = str(repo_dir or "").rstrip("/")
    if not repo_dir.endswith("/FriendChip"):
        return None
    return (
        f"hpc_repo_dir ends in /FriendChip, so the manifest would resolve to "
        f"{repo_dir}/FriendChip/pixi.toml. It should name the PARENT "
        f"directory — probably {repo_dir.rsplit('/', 1)[0]!r}."
    )


def _slurm(cfg: dict[str, Any]) -> dict[str, Any]:
    merged = default_slurm_settings()
    merged.update(cfg)
    return merged


# ---------------------------------------------------------------------------
# submit_slurm_array.sh
# ---------------------------------------------------------------------------

# A common partition maximum (`scontrol show partition` names yours): scaling a
# per-position time limit by positions-per-task must not sail past it, because a
# request above the partition's MaxTime pends forever instead of failing.
_PARTITION_MAX_SECONDS = 10 * 24 * 3600


def generate_array_submit_script(
    config: dict[str, Any],
    slurm_cfg: dict[str, Any],
) -> str:
    s = _slurm(slurm_cfg)
    hpc_path = s["hpc_experiment_path"]
    repo_dir = s["hpc_repo_dir"]
    account  = s["account"]
    email    = s["email"]
    conc     = s["array_concurrency"]
    per_task = max(1, int(s.get("array_positions_per_task", 1) or 1))
    # Array stages are per-position, so their wall clock scales with the slice
    # size. The serial setup/final jobs process the whole experiment regardless
    # and are deliberately left alone.
    #
    # The PER-POSITION bases are emitted and the scaling happens in the SHELL,
    # against the runtime `POSITIONS_PER_TASK`. Computing them here instead meant
    # a script generated at 1 position/task and submitted with
    # `POSITIONS_PER_TASK=5` handed five positions to each task while still
    # asking for the four/eight-hour single-position limits — and its own banner
    # said "per-stage time limits are scaled x5". The reverse
    # override over-requested time and wasted queue priority. An explicit
    # `DENOISE_TIME=` is still an intentional override and is untouched, because
    # `${VAR:-default}` never evaluates the default when VAR is set.
    _t_denoise_base = "04:00:00"
    _t_segment_base = "08:00:00"
    _t_track_base   = "08:00:00"
    _t_lineage_base = "08:00:00"
    _time_cap_s = _PARTITION_MAX_SECONDS

    _hpc_path_q = shlex.quote(hpc_path)
    _repo_dir_q = shlex.quote(repo_dir)
    _account_q  = shlex.quote(account)
    _cpu_part_q = shlex.quote(s["cpu_partition"])
    _gpu_part_q = shlex.quote(s["gpu_partition"])
    _gpu_gres_q = shlex.quote(s["gpu_gres"])

    if email:
        _email_q = shlex.quote(email)
        mail_block = (
            f"\n_FC_EMAIL={_email_q}"
            '\n# SLURM mails per array TASK, not per stage. `--mail-type ALL` on a 20-position'
            '\n# array is 20x(BEGIN+END) per array stage — ~160 messages for a four-stage run,'
            '\n# which is what a real run on 2026-08-24 produced. Arrays therefore get FAIL only'
            '\n# (a broken task must still speak up); the serial setup/final jobs get ALL, which'
            '\n# is exactly one start and one end for the whole run. The per-stage cadence comes'
            '\n# from the reporter jobs below, which see the array\'s WHOLE outcome — one task'
            '\n# never can, which is why "let task 1 notify" was rejected.'
            '\nSBATCH_MAIL_ARRAY_OPTS="--mail-user $_FC_EMAIL --mail-type FAIL"'
            '\nSBATCH_MAIL_SERIAL_OPTS="--mail-user $_FC_EMAIL --mail-type ALL"'
        )
    else:
        mail_block = '\nSBATCH_MAIL_ARRAY_OPTS=""\nSBATCH_MAIL_SERIAL_OPTS=""'

    return f"""\
#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# FriendChip  ·  Array pipeline  ·  {ARRAY_SUBMIT_NAME}
# Usage    : bash {ARRAY_SUBMIT_NAME}
{_STAMP_PREFIX} {GENERATOR_REVISION}   (`friendchip status` warns when this is behind)
# Override : SEGMENT_GRES=gpu:2 bash {ARRAY_SUBMIT_NAME}
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"

# ── Paths — override via environment variables if paths differ on the cluster ──
_FC_REPO_DIR={_repo_dir_q}
_FC_HPC_PATH={_hpc_path_q}
HPC_REPO_DIR="${{HPC_REPO_DIR:-$_FC_REPO_DIR}}"
EXPERIMENT_PATH="${{EXPERIMENT_PATH:-$_FC_HPC_PATH}}"
CONFIG="$EXPERIMENT_PATH/friendchip_config.json"
MANIFEST="${{FRIENDCHIP_MANIFEST:-$HPC_REPO_DIR/FriendChip/pixi.toml}}"
PIXI="${{PIXI_BIN:-$HOME/.pixi/bin/pixi}}"

# ── SLURM account & partitions ────────────────────────────────────────────────
_FC_ACCOUNT={_account_q}
_FC_CPU_PART={_cpu_part_q}
_FC_GPU_PART={_gpu_part_q}
_FC_GPU_GRES={_gpu_gres_q}
# A blank account submits without `--account`, so SLURM charges your default one.
ACCOUNT="${{SLURM_ACCOUNT:-$_FC_ACCOUNT}}"
CPU_PARTITION="${{CPU_PARTITION:-$_FC_CPU_PART}}"
GPU_PARTITION="${{GPU_PARTITION:-$_FC_GPU_PART}}"
ARRAY_CONCURRENCY="${{ARRAY_CONCURRENCY:-{conc}}}"

# ── How many positions ONE array task processes ───────────────────────────────
# 1 (default) = one position per task, the widest array.
# >1          = fewer, fatter tasks — each runs `--positions p1,p2,...` in ONE
#               FriendChip process, so the stage's own GPU planner sizes to the
#               card instead of being handed a single job it can only size at 1.
#
# WHICH IS RIGHT DEPENDS ON THE CLUSTER, and it is not guessable from here.
# A wide array wins when you can actually hold many GPUs at once. Where the QoS
# allows the whole GROUP one GPU, array width above 1 is inert (tasks pend on
# QOSGrpGRES against an idle node) and the only way to use a large card is to hand
# one task several positions: measured on a 32 GB V100, n_jobs>=8 -> cap=6
# concurrent positions on that one card, against cap=1 for a single-position task.
POSITIONS_PER_TASK="${{POSITIONS_PER_TASK:-{per_task}}}"
{mail_block}

# Scale a per-position hh:mm:ss by the runtime slice size, capped at the
# partition maximum: a task that processes N positions needs roughly N times the
# wall clock of a one-position task, and a timeout mid-array cancels the chain
# with only a TIMEOUT in sacct to show for it. A value that does not parse is
# returned unchanged. Tested by rendering the script and running it in bash.
_fc_scale_time() {{
    local hhmmss="$1" factor="$2"
    local h m sec total
    IFS=: read -r h m sec <<< "$hhmmss"
    if ! [[ "$h" =~ ^[0-9]+$ && "$m" =~ ^[0-9]+$ && "$sec" =~ ^[0-9]+$ ]]; then
        printf '%s' "$hhmmss"; return 0
    fi
    total=$(( (10#$h * 3600 + 10#$m * 60 + 10#$sec) * factor ))
    if (( total > {_time_cap_s} )); then total={_time_cap_s}; fi
    printf '%02d:%02d:%02d' $(( total / 3600 )) $(( (total % 3600) / 60 )) $(( total % 60 ))
}}

# ── Per-stage resource defaults — override any of these via env vars ──────────
SETUP_CPUS="${{SETUP_CPUS:-4}}"
SETUP_MEM="${{SETUP_MEM:-32G}}"
SETUP_TIME="${{SETUP_TIME:-04:00:00}}"
SETUP_GRES="${{SETUP_GRES:-}}"

DENOISE_CPUS="${{DENOISE_CPUS:-4}}"
DENOISE_MEM="${{DENOISE_MEM:-32G}}"
DENOISE_TIME="${{DENOISE_TIME:-$(_fc_scale_time {_t_denoise_base} "$POSITIONS_PER_TASK")}}"
DENOISE_GRES="${{DENOISE_GRES:-}}"

SEGMENT_CPUS="${{SEGMENT_CPUS:-20}}"
SEGMENT_MEM="${{SEGMENT_MEM:-64G}}"
SEGMENT_TIME="${{SEGMENT_TIME:-$(_fc_scale_time {_t_segment_base} "$POSITIONS_PER_TASK")}}"
SEGMENT_GRES="${{SEGMENT_GRES:-$_FC_GPU_GRES}}"

TRACK_CPUS="${{TRACK_CPUS:-20}}"
TRACK_MEM="${{TRACK_MEM:-64G}}"
TRACK_TIME="${{TRACK_TIME:-$(_fc_scale_time {_t_track_base} "$POSITIONS_PER_TASK")}}"
TRACK_GRES="${{TRACK_GRES:-$_FC_GPU_GRES}}"

LINEAGE_CPUS="${{LINEAGE_CPUS:-20}}"
LINEAGE_MEM="${{LINEAGE_MEM:-64G}}"
LINEAGE_TIME="${{LINEAGE_TIME:-$(_fc_scale_time {_t_lineage_base} "$POSITIONS_PER_TASK")}}"
LINEAGE_GRES="${{LINEAGE_GRES:-$_FC_GPU_GRES}}"

FINAL_CPUS="${{FINAL_CPUS:-20}}"
FINAL_MEM="${{FINAL_MEM:-64G}}"
FINAL_TIME="${{FINAL_TIME:-08:00:00}}"
FINAL_GRES="${{FINAL_GRES:-}}"

# ── Directories ───────────────────────────────────────────────────────────────
STATE_DIR="${{STATE_DIR:-$EXPERIMENT_PATH/slurm_array}}"
LOG_DIR="${{LOG_DIR:-$EXPERIMENT_PATH/slurm_logs}}"
# One manifest PER SUBMISSION. Array tasks read it when they START,
# not when they are submitted, so a shared positions.txt rewritten by a second
# submission reassigned the first job's still-queued tasks to other positions.
# Never rewritten after this script exits; kept for diagnosis.
SUBMISSION_ID="${{SUBMISSION_ID:-$(date +%Y%m%dT%H%M%S)-$$}}"
POSITIONS_FILE="${{POSITIONS_FILE:-$STATE_DIR/positions-$SUBMISSION_ID.txt}}"
if [[ -e "$POSITIONS_FILE" ]]; then
    echo "$POSITIONS_FILE already exists — refusing to overwrite a manifest queued tasks may read." >&2
    exit 1
fi

if ! command -v sbatch >/dev/null 2>&1; then
    echo "sbatch not found — run this script on the cluster login node." >&2
    exit 1
fi

mkdir -p "$STATE_DIR" "$LOG_DIR"

# ── Read the config: selected positions, and which optional stages will run ──
# The stage flags are decided HERE, from the config the cluster will actually
# use, rather than baked in when this script was generated — the same reason the
# position list is read at submit time. An edit to friendchip_config.json then
# takes effect without regenerating anything.
STAGE_FLAGS="$STATE_DIR/stage_flags.sh"
python3 - "$CONFIG" "$POSITIONS_FILE" "$STAGE_FLAGS" <<'PY'
import json, sys
from pathlib import Path
cfg = json.loads(Path(sys.argv[1]).read_text())
positions = (cfg.get("positions") or {{}}).get("selected") or []
if not positions:
    sys.exit("ERROR: No positions in config — run bio2tiff first.")
Path(sys.argv[2]).write_text("\\n".join(positions) + "\\n")
print(f"Positions ({{len(positions)}}): {{', '.join(positions)}}")

# `denoising.channels` IS the stage's off switch and the runner honours it
# explicitly ("denoising.channels is empty — nothing to denoise, skipping the
# stage"). Submitting the array anyway costs 20 queue entries, 20 dependency
# edges and 20 chances to emit a FAIL mail, all describing work that cannot
# happen. Do NOT gate this on `segmentation.use_denoised`: denoised images are an
# output a user may want for inspection even when segmentation reads raw TIFFs —
# the consumer flag is a different question from the stage's own switch.
channels = (cfg.get("denoising") or {{}}).get("channels", "*")
denoise_runs = not (isinstance(channels, list) and not channels)
Path(sys.argv[3]).write_text(f"DENOISE_RUNS={{1 if denoise_runs else 0}}\\n")
if not denoise_runs:
    print("denoising: skipped — denoising.channels is empty (the stage would no-op).")
PY

# shellcheck source=/dev/null
source "$STAGE_FLAGS"

POSITION_COUNT="$(wc -l < "$POSITIONS_FILE" | tr -d '[:space:]')"
if [[ "$POSITION_COUNT" -lt 1 ]]; then
    echo "No positions in $POSITIONS_FILE." >&2; exit 1
fi

if [[ "$POSITIONS_PER_TASK" -lt 1 ]]; then
    echo "POSITIONS_PER_TASK must be >= 1 (got $POSITIONS_PER_TASK)." >&2; exit 1
fi

# ceil(POSITION_COUNT / POSITIONS_PER_TASK)
TASK_COUNT=$(( (POSITION_COUNT + POSITIONS_PER_TASK - 1) / POSITIONS_PER_TASK ))

# SLURM rejects an array index at or above the cluster's MaxArraySize at submit
# time rather than truncating the array, and the indices here run 1..TASK_COUNT.
# The ceiling is read from `scontrol show config` on this node; when scontrol is
# missing or its answer cannot be read, SLURM's default (1001) is assumed and the
# message says so. Fattening the tasks is the way out of it.
MAX_ARRAY_SIZE=""
if command -v scontrol >/dev/null 2>&1; then
    while IFS= read -r _fc_line; do
        if [[ "$_fc_line" =~ ^[[:space:]]*MaxArraySize[[:space:]]*=[[:space:]]*([0-9]{{1,9}})[[:space:]]*$ ]]; then
            MAX_ARRAY_SIZE=$(( 10#${{BASH_REMATCH[1]}} ))
            break
        fi
    done < <(scontrol show config 2>/dev/null || true)
fi
if [[ -n "$MAX_ARRAY_SIZE" ]]; then
    MAX_ARRAY_SOURCE="reported by scontrol show config"
else
    MAX_ARRAY_SIZE=1001
    MAX_ARRAY_SOURCE="assumed: SLURM's default, scontrol gave no value"
fi
MAX_ARRAY_INDEX=$(( MAX_ARRAY_SIZE - 1 ))
if [[ "$TASK_COUNT" -gt "$MAX_ARRAY_INDEX" ]]; then
    echo "TASK_COUNT=$TASK_COUNT exceeds the highest array index, $MAX_ARRAY_INDEX." >&2
    echo "  SLURM MaxArraySize is $MAX_ARRAY_SIZE ($MAX_ARRAY_SOURCE)." >&2
    echo "Raise POSITIONS_PER_TASK (currently $POSITIONS_PER_TASK)." >&2
    exit 1
fi

if [[ -n "$ARRAY_CONCURRENCY" ]]; then
    ARRAY_SPEC="1-${{TASK_COUNT}}%${{ARRAY_CONCURRENCY}}"
else
    ARRAY_SPEC="1-${{TASK_COUNT}}"
fi

if [[ "$POSITIONS_PER_TASK" -gt 1 ]]; then
    echo "Submitting array pipeline for $POSITION_COUNT position(s)"
    echo "  $TASK_COUNT task(s) x up to $POSITIONS_PER_TASK position(s)  [$ARRAY_SPEC]"
    echo "  per-stage time limits are scaled x$POSITIONS_PER_TASK (capped at 10 days)"
else
    echo "Submitting array pipeline for $POSITION_COUNT position(s)  [$ARRAY_SPEC]"
fi
echo "Logs: $LOG_DIR"

export POSITIONS_FILE CONFIG MANIFEST PIXI POSITIONS_PER_TASK

# ── Helper: submit an array job ───────────────────────────────────────────────
submit_array_stage() {{
    local stage="$1" partition="$2" gres="$3" cpus="$4" mem="$5" time_limit="$6"
    local dependency="${{7:-}}"
    local opts=(
        --parsable
        --job-name "fc_${{stage}}"
        --chdir "$HPC_REPO_DIR"
        --output "$LOG_DIR/${{stage}}_%A_%a.out"
        --error  "$LOG_DIR/${{stage}}_%A_%a.err"
        --array  "$ARRAY_SPEC"
        --partition "$partition"
        --cpus-per-task "$cpus"
        --mem "$mem"
        --time "$time_limit"
        --export "ALL,STAGE=${{stage}}"
        ${{SBATCH_MAIL_ARRAY_OPTS}}
    )
    [[ -n "$ACCOUNT"    ]] && opts+=(--account "$ACCOUNT")
    [[ -n "$gres"       ]] && opts+=(--gres "$gres")
    [[ -n "$dependency" ]] && opts+=(--dependency "afterok:$dependency")
    sbatch "${{opts[@]}}" "$SCRIPT_DIR/{STAGE_SCRIPT_NAME}"
}}

# ── Helper: submit a serial (non-array) job ───────────────────────────────────
submit_serial_stage() {{
    local stage="$1" partition="$2" gres="$3" cpus="$4" mem="$5" time_limit="$6"
    local dependency="${{7:-}}"
    local opts=(
        --parsable
        --job-name "fc_${{stage}}"
        --chdir "$HPC_REPO_DIR"
        --output "$LOG_DIR/${{stage}}_%j.out"
        --error  "$LOG_DIR/${{stage}}_%j.err"
        --partition "$partition"
        --cpus-per-task "$cpus"
        --mem "$mem"
        --time "$time_limit"
        --export "ALL,STAGE=${{stage}}"
        ${{SBATCH_MAIL_SERIAL_OPTS}}
    )
    [[ -n "$ACCOUNT"    ]] && opts+=(--account "$ACCOUNT")
    [[ -n "$gres"       ]] && opts+=(--gres "$gres")
    [[ -n "$dependency" ]] && opts+=(--dependency "afterok:$dependency")
    sbatch "${{opts[@]}}" "$SCRIPT_DIR/{STAGE_SCRIPT_NAME}"
}}

# ── Helper: submit the per-stage reporter for an array ────────────────────────
# One tiny CPU job per array stage, gated on `afterany` — NOT `afterok`, because a
# summary is most valuable exactly when a task failed, and `afterok` would cancel
# the reporter in that case. It reads the array's outcome from SLURM's own
# accounting (`sacct`) and sends ONE notification for the stage.
#
# Why a separate job and not coordination inside FriendChip: a counter file that
# the last task increments looks simpler and is not — a task killed by the OOM
# killer never increments, so the run that most needs a notification is the one
# that never sends one. `sacct` records that task's state regardless.
#
# Reporters carry NO mail options: they exist to replace SLURM's per-task mail,
# so mailing about them would reintroduce what they remove.
submit_reporter_job() {{
    local stage="$1" array_job="$2"
    local opts=(
        --parsable
        --job-name "fc_report_${{stage}}"
        --chdir "$HPC_REPO_DIR"
        --output "$LOG_DIR/report_${{stage}}_%j.out"
        --error  "$LOG_DIR/report_${{stage}}_%j.err"
        --partition "$CPU_PARTITION"
        --cpus-per-task 1
        --mem "${{REPORT_MEM:-2G}}"
        --time "${{REPORT_TIME:-00:15:00}}"
        --dependency "afterany:$array_job"
        --export "ALL,STAGE=report,REPORT_STAGE=${{stage}},REPORT_ARRAY_JOB=${{array_job}}"
    )
    [[ -n "$ACCOUNT" ]] && opts+=(--account "$ACCOUNT")
    sbatch "${{opts[@]}}" "$SCRIPT_DIR/{STAGE_SCRIPT_NAME}"
}}

# ── Submit jobs ───────────────────────────────────────────────────────────────
setup_job=$(submit_serial_stage   setup        "$CPU_PARTITION" "$SETUP_GRES"   "$SETUP_CPUS"   "$SETUP_MEM"   "$SETUP_TIME")
echo "setup:        $setup_job"

REPORTER_JOBS=()

if [[ "${{DENOISE_RUNS:-1}}" == "1" ]]; then
    denoise_job=$(submit_array_stage denoising "$CPU_PARTITION" "$DENOISE_GRES" "$DENOISE_CPUS" "$DENOISE_MEM" "$DENOISE_TIME" "$setup_job")
    echo "denoising:    $denoise_job  (×$POSITION_COUNT)"
    REPORTER_JOBS+=("$(submit_reporter_job denoising "$denoise_job")")
    segment_dep="$denoise_job"
    denoise_line="  denoising:    $denoise_job  (×$POSITION_COUNT)"
else
    # Not submitted at all — segmentation depends on setup directly, so the chain
    # has one fewer link rather than a link that does nothing.
    denoise_job=""
    segment_dep="$setup_job"
    denoise_line="  denoising:    skipped (denoising.channels is empty)"
fi

segment_job=$(submit_array_stage  segmentation "$GPU_PARTITION" "$SEGMENT_GRES" "$SEGMENT_CPUS" "$SEGMENT_MEM" "$SEGMENT_TIME" "$segment_dep")
echo "segmentation: $segment_job  (×$POSITION_COUNT)"
REPORTER_JOBS+=("$(submit_reporter_job segmentation "$segment_job")")

track_job=$(submit_array_stage    tracking     "$GPU_PARTITION" "$TRACK_GRES"   "$TRACK_CPUS"   "$TRACK_MEM"   "$TRACK_TIME"   "$segment_job")
echo "tracking:     $track_job  (×$POSITION_COUNT)"
REPORTER_JOBS+=("$(submit_reporter_job tracking "$track_job")")

lineage_job=$(submit_array_stage  lineage      "$GPU_PARTITION" "$LINEAGE_GRES" "$LINEAGE_CPUS" "$LINEAGE_MEM" "$LINEAGE_TIME" "$track_job")
echo "lineage:      $lineage_job  (×$POSITION_COUNT)"
REPORTER_JOBS+=("$(submit_reporter_job lineage "$lineage_job")")

final_job=$(submit_serial_stage   final        "$CPU_PARTITION" "$FINAL_GRES"   "$FINAL_CPUS"   "$FINAL_MEM"   "$FINAL_TIME"   "$lineage_job")
echo "final:        $final_job"

_monitor_ids="$setup_job"
[[ -n "$denoise_job" ]] && _monitor_ids="$_monitor_ids,$denoise_job"
_monitor_ids="$_monitor_ids,$segment_job,$track_job,$lineage_job,$final_job"
_reporter_ids="$(IFS=,; echo "${{REPORTER_JOBS[*]}}")"

cat <<EOF

Array pipeline submitted:
  setup:        $setup_job
$denoise_line
  segmentation: $segment_job  (×$POSITION_COUNT)
  tracking:     $track_job  (×$POSITION_COUNT)
  lineage:      $lineage_job  (×$POSITION_COUNT)
  final:        $final_job

Per-stage reporters (afterany — they run even when a task failed):
  $_reporter_ids

Monitor:
  squeue -j $_monitor_ids
Logs:
  $LOG_DIR/
EOF
"""


# ---------------------------------------------------------------------------
# slurm_stage.sh
# ---------------------------------------------------------------------------


def _stage_env(stage: str) -> str:
    """The pixi env a stage runs in, from its ``StageDefinition`` — declared once
    (PLAN). The dispatcher restated it by hand and got ``accessory_masks`` wrong
    (``bioio``; the registry says ``omnipose``) on a line a user uncomments."""
    from friendchip.stages.registry import STAGES

    return STAGES[stage].env


#: The per-position array stages, in dispatch order.
_ARRAY_STAGES: tuple[str, ...] = ("denoising", "segmentation", "tracking", "lineage")
#: The array stages the submit script sends to ``GPU_PARTITION``, and so the only
#: jobs that load ``CUDA_MODULE``: a CPU job has no GPU for
#: ``nvidia-smi`` to find and no use for the module.
_GPU_STAGES: tuple[str, ...] = ("segmentation", "tracking", "lineage")


def _array_block(indent: str = " " * 12) -> str:
    """The array stages' ``case`` arms, each env from the registry."""
    env_w = max(len(_stage_env(s)) for s in _ARRAY_STAGES)
    stage_w = max(len(s) for s in _ARRAY_STAGES)
    lines = []
    for s in _ARRAY_STAGES:
        arm = f"{s})".ljust(stage_w + 1)
        lines.append(
            f"{indent}{arm} run_stage {_stage_env(s):<{env_w}} {s:<{stage_w}} "
            '--positions "$POS" ;;'
        )
    return "\n".join(lines) + "\n"


def _final_block(indent: str = " " * 8) -> str:
    """Render the ``final`` case's stage calls: ``GROWTH_ANALYSIS_STAGE_ORDER``, then
    the optical-flow stages (``PIPELINE_FLOW_STAGE_ORDER``), as
    ``run_pipeline.sh`` orders them.

    Rendered, never restated: a hand-maintained copy of the analysis stage list drifts
    (this one named five stages against eleven, so six analyses never ran on the
    cluster, invisibly, since the previous machine's reports still read green). The
    same rule derives ``cli.main.GROWTH_ANALYSIS_STAGES``.

    """
    order = (*GROWTH_ANALYSIS_STAGE_ORDER, *PIPELINE_FLOW_STAGE_ORDER)
    env_w = max(len(env) for env, _ in order)
    lines: list[str] = []
    for env, stage in order:
        if stage == "data_quality":
            lines += [
                f"{indent}# Ground-truth QC of the table growth_analysis just "
                "wrote, before the",
                f"{indent}# stats that rest on it. A REVIEW NEEDED verdict exits 0 "
                "(reported,",
                f"{indent}# not fatal); a missing input exits 1.",
            ]
        if (env, stage) == PIPELINE_FLOW_STAGE_ORDER[0]:
            lines.append(
                f"{indent}# Optical flow: each exits 0 at once unless the config "
                "turns it on."
            )
        lines.append(f"{indent}run_stage {env:<{env_w}} {stage}")
    return "\n".join(lines) + "\n"


def generate_stage_script(
    config: dict[str, Any],
    slurm_cfg: dict[str, Any],
) -> str:
    s = _slurm(slurm_cfg)
    hpc_path = s["hpc_experiment_path"]
    repo_dir = s["hpc_repo_dir"]
    _hpc_path_q = shlex.quote(hpc_path)
    _repo_dir_q = shlex.quote(repo_dir)
    if s.get("cuda_module"):
        cuda_default = s["cuda_module"]
        _cuda_q = shlex.quote(cuda_default)
        cuda_block = f'_FC_CUDA_MODULE={_cuda_q}\nCUDA_MODULE="${{CUDA_MODULE:-$_FC_CUDA_MODULE}}"\n'
    else:
        cuda_block = 'CUDA_MODULE="${CUDA_MODULE:-}"\n'
    _gpu_list = ", ".join(_GPU_STAGES)
    _gpu_arm = " | ".join(_GPU_STAGES)

    return f"""\
#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# FriendChip  ·  Stage dispatcher  ·  {STAGE_SCRIPT_NAME}
# Executed by SLURM via {ARRAY_SUBMIT_NAME}.  Do not run directly.
{_STAMP_PREFIX} {GENERATOR_REVISION}   (`friendchip status` warns when this is behind)
# Serial stages : setup (bio2tiff), final (growth analysis)
# Array stages  : denoising, segmentation, tracking, lineage
#                 — each SLURM_ARRAY_TASK_ID takes POSITIONS_PER_TASK position(s)
#                 (crop/stab is applied on-the-fly inside denoising)
# Reporter      : report — one per array stage, afterany, sends the stage summary
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"

: "${{STAGE:?STAGE must be set by the submit script}}"

# ── Paths ─────────────────────────────────────────────────────────────────────
_FC_REPO_DIR={_repo_dir_q}
_FC_HPC_PATH={_hpc_path_q}
HPC_REPO_DIR="${{HPC_REPO_DIR:-$_FC_REPO_DIR}}"
EXPERIMENT_PATH="${{EXPERIMENT_PATH:-$_FC_HPC_PATH}}"
CONFIG="$EXPERIMENT_PATH/friendchip_config.json"
MANIFEST="${{FRIENDCHIP_MANIFEST:-$HPC_REPO_DIR/FriendChip/pixi.toml}}"
PIXI="${{PIXI_BIN:-$HOME/.pixi/bin/pixi}}"

cd "$HPC_REPO_DIR"

# ── Module system + optional CUDA ────────────────────────────────────────────
# CUDA_MODULE is loaded by the GPU stages only ({_gpu_list}).
# A CPU job neither needs it nor has a GPU for nvidia-smi to find. A node with no
# `module` command skips the load with a note. nvidia-smi is a diagnostic: its
# failure is not the job's. Nor is a `module load` that fails: the job says so
# on stderr and runs its stage, as the pixi envs carry their own CUDA runtime.
{cuda_block}
source /etc/profile.d/modules.sh 2>/dev/null || true
module purge 2>/dev/null || true
if [[ -n "$CUDA_MODULE" ]]; then
    case "$STAGE" in
        {_gpu_arm})
            if command -v module >/dev/null 2>&1; then
                if ! module load "$CUDA_MODULE"; then
                    echo "[$STAGE] module load $CUDA_MODULE failed; the stage runs without it" >&2
                fi
            else
                echo "[$STAGE] no 'module' command on this node; CUDA_MODULE=$CUDA_MODULE not loaded" >&2
            fi
            nvidia-smi || true
            ;;
    esac
fi

# ── Cache dirs (avoids home-dir quota issues on scratch filesystems) ──────────
# MPLCONFIGDIR only. XDG_CACHE_HOME is deliberately NOT redirected: pixi's PACKAGE
# cache lives under it (~/.cache/rattler), and pointing that at node-local scratch
# both defeats the hardlinks into .pixi/envs and can fill a small filesystem —
# measured 2026-08-24, an install with the cache on a 20 GB tmpfs died with ENOSPC
# while $HOME had 61 TB free. Font caches belong on scratch; a package store does not.
export MPLCONFIGDIR="${{MPLCONFIGDIR:-${{TMPDIR:-$PWD}}/matplotlib-cache}}"
mkdir -p "$MPLCONFIGDIR"

# ── Helpers ───────────────────────────────────────────────────────────────────
# Returns this task's slice of POSITIONS_FILE as one comma-separated list, which is
# exactly what `friendchip <stage> --positions` already accepts. With
# POSITIONS_PER_TASK=1 the slice is a single line and the behaviour is identical to
# the one-position-per-task form this replaced.
selected_positions() {{
    : "${{POSITIONS_FILE:?POSITIONS_FILE must be set for array stages}}"
    local task_id="${{SLURM_ARRAY_TASK_ID:-1}}"
    local per="${{POSITIONS_PER_TASK:-1}}"
    [[ "$per" -ge 1 ]] || per=1
    local first=$(( (task_id - 1) * per + 1 ))
    local last=$(( task_id * per ))
    local pos
    # Blank lines are dropped BEFORE slicing, so a stray newline cannot shift the
    # window or leave a trailing comma that `--positions` would read as an empty name.
    pos="$(sed '/^[[:space:]]*$/d' "$POSITIONS_FILE" | sed -n "${{first}},${{last}}p" | paste -sd, -)"
    if [[ -z "$pos" ]]; then
        echo "No positions for SLURM_ARRAY_TASK_ID=$task_id (lines $first-$last of $POSITIONS_FILE)" >&2
        exit 1
    fi
    printf '%s\\n' "$pos"
}}

# One door for "invoke friendchip in a pixi env". `run_stage` is the stage-shaped
# convenience over it; the reporter needs a SUBCOMMAND (`notify array-summary`),
# whose `--config` belongs to the subparser and so cannot be slotted in by
# `run_stage`'s fixed argument order. Both go through here so the LD_LIBRARY_PATH
# fix below cannot be applied to one and forgotten on the other.
run_friendchip() {{
    local env="$1"; shift
    # The env's own libstdc++ must win over the node's. MEASURED on Debian 10 GPU
    # nodes: the system libstdc++ has no
    # GLIBCXX_3.4.29 while the pixi env's does. `import numpy` alone succeeds,
    # but `import torch` FIRST loads the system library and numpy then binds
    # against it and dies with
    #     libstdc++.so.6: version `GLIBCXX_3.4.29' not found
    # taking down every GPU stage at import. A utility node with a newer base
    # image masks it completely, so this is only reproducible on the real
    # partition. Set PER ENV because each environment has its own prefix, and
    # derived from the manifest rather than $CONDA_PREFIX, which `pixi run` only
    # defines INSIDE the command it launches — too late to matter here.
    local env_lib
    env_lib="$(dirname "$MANIFEST")/.pixi/envs/$env/lib"
    LD_LIBRARY_PATH="${{env_lib}}${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}" \
        "$PIXI" run --manifest-path "$MANIFEST" -e "$env" friendchip "$@"
}}

run_stage() {{
    local env="$1" stage="$2"; shift 2
    run_friendchip "$env" "$stage" --config "$CONFIG" "$@"
}}

# ── Stage dispatch ────────────────────────────────────────────────────────────
echo "[$STAGE] starting at $(date) on $(hostname)"

case "$STAGE" in
    # ── Serial stages ────────────────────────────────────────────────────────
    setup)
        run_stage {_stage_env("bio2tiff")} bio2tiff
        ;;
    final)
{_final_block()}        ;;
    # ── Per-position array stages ────────────────────────────────────────────
    denoising | segmentation | tracking | lineage)
        POS="$(selected_positions)"
        echo "[$STAGE] position(s) $POS — task ${{SLURM_ARRAY_TASK_ID}} — $(date)"
        case "$STAGE" in
{_array_block()}        esac
        ;;
    # ── Per-array-stage reporter ─────────────────────────────────────────────
    # Submitted with --dependency=afterany:<array job>, so it runs whatever the
    # array did. It reads the array's outcome from SLURM's own accounting and
    # sends ONE notification for the stage — the per-stage cadence that per-task
    # mail destroys. FriendChip's own stage reports are one shard per task
    # (`<stage>.scope-<positions>.json`, folded by `friendchip status`), and a
    # task SLURM killed (OUT_OF_MEMORY, TIMEOUT) never finishes its shard, so
    # only the accounting can say why it stopped.
    report)
        : "${{REPORT_STAGE:?REPORT_STAGE must be set for the report stage}}"
        : "${{REPORT_ARRAY_JOB:?REPORT_ARRAY_JOB must be set for the report stage}}"
        echo "[report] summarising $REPORT_STAGE (array $REPORT_ARRAY_JOB)"
        run_friendchip bioio notify array-summary --config "$CONFIG" \
            --stage "$REPORT_STAGE" --job-id "$REPORT_ARRAY_JOB"
        ;;
    *)
        echo "Unknown STAGE=$STAGE. Expected: setup, denoising, segmentation," >&2
        echo "  tracking, lineage, final, report." >&2
        exit 1
        ;;
esac

echo "[$STAGE] completed at $(date)"
"""


# ---------------------------------------------------------------------------
# Write scripts to disk
# ---------------------------------------------------------------------------

def write_slurm_scripts(
    source_dir: Path,
    config: dict[str, Any],
    slurm_cfg: dict[str, Any],
) -> dict[str, Path]:
    """
    Write both SLURM scripts to <source_dir>/.
    Returns {script_name: path}.

    Args:
        source_dir: The experiment's source directory (created if absent); both
            scripts are written there atomically, executable, replacing any older
            ones.
        config: The experiment config the scripts are generated from.
        slurm_cfg: The ``slurm`` settings to generate with, the cluster
            experiment path already resolved (see
            ``resolve_hpc_experiment_path``).
    """
    source_dir = Path(source_dir).expanduser().resolve()
    source_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    def _write(name: str, content: str) -> Path:
        path = source_dir / name
        save_text_atomic(path, content, mode=0o755)
        return path

    written[ARRAY_SUBMIT_NAME] = _write(
        ARRAY_SUBMIT_NAME, generate_array_submit_script(config, slurm_cfg)
    )
    written[STAGE_SCRIPT_NAME] = _write(
        STAGE_SCRIPT_NAME, generate_stage_script(config, slurm_cfg)
    )
    return written


# ---------------------------------------------------------------------------
# Reading an array job's outcome back — the per-stage reporter. SLURM accounting
# (`sacct`) is the authority: an OOM-killed task writes no FriendChip report, and
# twenty tasks overwrite one `<stage>.json`.

#: `sacct` states that mean the task finished its work. Everything else — FAILED,
#: TIMEOUT, OUT_OF_MEMORY, CANCELLED, NODE_FAIL, PREEMPTED — is a loss and is
#: named individually in the summary rather than pooled under "not ok", because
#: which one it was decides what the user does next.
_SACCT_OK_STATES = frozenset({"COMPLETED"})

#: Steps `sacct` reports beneath each task (`123_4.batch`, `123_4.extern`). They
#: duplicate the task's own state, so counting them would multiply every number.
_SACCT_STEP_MARKER = "."


@dataclass(frozen=True)
class ArrayTaskOutcome:
    """One array task as SLURM accounts for it."""

    task_id: str
    state: str
    elapsed: str = ""
    exit_code: str = ""

    @property
    def ok(self) -> bool:
        return self.state in _SACCT_OK_STATES


@dataclass(frozen=True)
class ArraySummary:
    """What became of one array stage. ``error`` set means nothing was measured."""

    stage: str
    job_id: str
    tasks: list[ArrayTaskOutcome] = dataclass_field(default_factory=list)
    error: str = ""

    @property
    def n_total(self) -> int:
        return len(self.tasks)

    @property
    def n_ok(self) -> int:
        # Counted per task, never `total - len(failures)`: a summary that derives
        # its successes by subtraction reports a stage as fine whenever the loss
        # list is the thing that went missing.
        return sum(1 for t in self.tasks if t.ok)

    @property
    def failures(self) -> list[ArrayTaskOutcome]:
        return [t for t in self.tasks if not t.ok]

    def states(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for task in self.tasks:
            counts[task.state] = counts.get(task.state, 0) + 1
        return dict(sorted(counts.items()))


def _parse_sacct(raw: str) -> list[ArrayTaskOutcome]:
    """Parse ``sacct --parsable2`` output into one row per array TASK."""
    tasks: list[ArrayTaskOutcome] = []
    for line in raw.splitlines():
        parts = line.split("|")
        if len(parts) < 4:
            continue
        job_field, state, elapsed, exit_code = (p.strip() for p in parts[:4])
        if not job_field or job_field.lower() == "jobid":
            continue
        if _SACCT_STEP_MARKER in job_field:
            continue  # a .batch/.extern step, not the task
        # `CANCELLED by 1234` is one state with a provenance suffix.
        state = state.split(" by ")[0].strip()
        task_id = job_field.split("_", 1)[1] if "_" in job_field else job_field
        tasks.append(
            ArrayTaskOutcome(
                task_id=task_id, state=state, elapsed=elapsed, exit_code=exit_code
            )
        )
    return tasks


def summarise_array_job(
    stage: str, job_id: str, *, timeout: int = 60
) -> ArraySummary:
    """Ask ``sacct`` how array *job_id* ended. Never raises.

    A failure to *measure* is reported as ``error`` rather than as an empty
    success — "0 tasks, all fine" is the shape of status record this repo keeps
    banning, and on a cluster with no accounting daemon it would be the normal
    output.

    Args:
        stage: The stage the array job ran, recorded in the summary.
        job_id: The SLURM array job id passed to ``sacct -j``.
        timeout: Seconds to wait for ``sacct`` before reporting a timeout error.
    """
    cmd = [
        "sacct", "-j", str(job_id), "--parsable2", "--noheader",
        "--format=JobID,State,Elapsed,ExitCode",
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError:
        return ArraySummary(stage, str(job_id), error="sacct not found on this host")
    except subprocess.TimeoutExpired:
        return ArraySummary(stage, str(job_id), error=f"sacct timed out after {timeout}s")
    except OSError as exc:
        return ArraySummary(stage, str(job_id), error=f"sacct failed: {exc}")
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        return ArraySummary(
            stage, str(job_id),
            error=f"sacct exited {proc.returncode}: {detail[-1] if detail else 'no output'}",
        )
    tasks = _parse_sacct(proc.stdout)
    if not tasks:
        return ArraySummary(
            stage, str(job_id),
            error="sacct returned no rows for this job (accounting may be off)",
        )
    return ArraySummary(stage, str(job_id), tasks=tasks)
