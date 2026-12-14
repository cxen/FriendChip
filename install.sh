#!/usr/bin/env bash
# FriendChip installer / updater
#
# Installs the latest release (the highest v<version> tag), never main's newest
# commit; run again, it moves the install to a newer release if there is one.
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/cxen/FriendChip/main/install.sh | bash
#   bash install.sh                    # local run
#   bash install.sh --with-notebooks   # also install marimo as a global uv tool
#   bash install.sh --launcher-only    # only rewrite ~/.local/bin/friendchip for this checkout
#
# On a terminal it asks whether to update pixi, and uv and marimo when this installer
# installed them (recommended: Enter means yes). With no terminal it asks nothing and
# updates none of them.
#
# Environment overrides:
#   FRIENDCHIP_INSTALL_DIR   installation directory (default: ~/.local/share/friendchip)
#   FRIENDCHIP_WITH_NOTEBOOKS=1   same as --with-notebooks (for piped `curl | bash`)

set -euo pipefail

REPO_URL="https://github.com/cxen/FriendChip"
INSTALL_DIR="${FRIENDCHIP_INSTALL_DIR:-$HOME/.local/share/friendchip}"
BIN_DIR="$HOME/.local/bin"

# marimo is deliberately NOT a FriendChip dependency and NOT installed by default: the
# pipeline runs without it, and a user may not want notebooks or may already keep their own
# global marimo. --with-notebooks opts in.
#
# The set below is declarative on purpose. `marimo[recommended,lsp,mcp]` is marimo's OWN
# definition of its optional features, so it tracks upstream instead of drifting: it turns the
# Features tab in marimo's settings green and brings in sql (duckdb + polars + sqlglot),
# sandbox (pyzmq + uv), altair, nbformat, cryptography, pydantic-ai-slim[openai], ruff, and the
# LSP/MCP servers. Outside those extras: `ty` (Astral's type checker, the ruff companion) and
# the two Altair rendering backends. Last line is FriendChip's own — what the bundled templates
# import beyond what the extras already provide (polars and altair come via [recommended]).
WITH_NOTEBOOKS="${FRIENDCHIP_WITH_NOTEBOOKS:-0}"
MARIMO_SPEC='marimo[recommended,lsp,mcp]'
MARIMO_PKGS=(ty vegafusion vl-convert-python numpy scipy pillow plotly tifffile wigglystuff)
LAUNCHER_ONLY=0

for arg in "$@"; do
    case "$arg" in
        --with-notebooks|-n) WITH_NOTEBOOKS=1 ;;
        --launcher-only) LAUNCHER_ONLY=1 ;;
        -h|--help) sed -n '2,19p' "$0" | sed -e 's/^# //' -e 's/^#$//'; exit 0 ;;
        *) echo "unknown option: $arg (try --help)" >&2; exit 2 ;;
    esac
done

# ── colours ────────────────────────────────────────────────────────────────────
if [[ -t 1 ]]; then
    BOLD='\033[1m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
    RED='\033[0;31m'; CYAN='\033[0;36m'; NC='\033[0m'
else
    BOLD=''; GREEN=''; YELLOW=''; RED=''; CYAN=''; NC=''
fi

step() { echo -e "${GREEN}${BOLD}==>${NC}${BOLD} $*${NC}"; }
info() { echo -e "    $*"; }
warn() { echo -e "${YELLOW}warning:${NC} $*"; }
die()  { echo -e "${RED}error:${NC} $*" >&2; exit 1; }

# ── questions ──────────────────────────────────────────────────────────────────
# Whether to do a recommended update ($1, the question; $2, the command it runs).
# Enter means yes. The answer comes from the TERMINAL, never stdin: under
# `curl ... | bash` stdin is the script itself. With no terminal at all
# (`bash install.sh </dev/null`, CI, cron) it asks nothing and answers no: an
# unattended run never updates a tool on the machine.
# Call it only as an `if` condition, where `set -e` does not apply.
want_update() {
    local _ans=""
    if ! { : </dev/tty; } 2>/dev/null; then
        info "no terminal to ask on: not asking \"$1\" (run: $2)"
        return 1
    fi
    read -rp "    $1 (recommended) [Y/n] " _ans </dev/tty || return 1
    # A case pattern, not the lower-casing expansion: that is bash 4, and macOS
    # ships bash 3.2, where it is a "bad substitution" error.
    case "$_ans" in
        ''|[yY]|[yY][eE][sS]) return 0 ;;
    esac
    return 1
}

# ── what this installer installed ──────────────────────────────────────────────
# The tools this installer installed (uv, marimo), one name per line, so a later
# run and `friendchip self-update` offer to update those and never a copy the user
# installed themselves. Python's copy of the path rule is `user_config_dir` in
# src/friendchip/io/user_dirs.py; the maintainers' test suite holds the two to one
# answer (an empty XDG_CONFIG_HOME counts as unset in both).
TOOLS_RECORD="${XDG_CONFIG_HOME:-$HOME/.config}/friendchip/installed_tools.txt"

record_tool() {
    mkdir -p "$(dirname "$TOOLS_RECORD")"
    grep -qx "$1" "$TOOLS_RECORD" 2>/dev/null || printf '%s\n' "$1" >> "$TOOLS_RECORD"
}

installed_by_us() {
    grep -qx "$1" "$TOOLS_RECORD" 2>/dev/null
}

# ── wrapper script ─────────────────────────────────────────────────────────────
# The launcher is written here and nowhere else: a full install writes it at the end,
# and `--launcher-only` (what `friendchip self-update` runs after a move) writes only it,
# for the checkout this script sits in.
write_launcher() {
step "Writing $BIN_DIR/friendchip..."
mkdir -p "$BIN_DIR"

# The install directory chosen NOW is written into the launcher: the variable that
# chose it was scoped to this one command, so a launcher that re-read it at run time
# looked in the default directory instead. %q quotes any path, spaces
# included. FRIENDCHIP_INSTALL_DIR at run time still overrides it.
{
    printf '%s\n' '#!/usr/bin/env bash' \
        '# Auto-generated by FriendChip install.sh — do not edit by hand.' \
        '# Routes each stage subcommand to the correct pixi environment;' \
        '# -q keeps the pixi task banner out of the output.' \
        'set -euo pipefail'
    printf '_installed_at=%q\n' "$INSTALL_DIR"
} > "$BIN_DIR/friendchip"
cat >> "$BIN_DIR/friendchip" << 'WRAPPER'
REPO="${FRIENDCHIP_INSTALL_DIR:-$_installed_at}"
case "${1:-}" in
    segmentation|accessory_masks|segment)
        exec pixi run -q --manifest-path "$REPO/pixi.toml" -e omnipose  friendchip "$@" ;;
    tracking|lineage|track)
        exec pixi run -q --manifest-path "$REPO/pixi.toml" -e tracking  friendchip "$@" ;;
    *)
        exec pixi run -q --manifest-path "$REPO/pixi.toml" -e bioio     friendchip "$@" ;;
esac
WRAPPER
chmod +x "$BIN_DIR/friendchip"
}

if [[ "$LAUNCHER_ONLY" == 1 ]]; then
    INSTALL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    write_launcher
    exit 0
fi

# ── prerequisites ──────────────────────────────────────────────────────────────
command -v git  &>/dev/null || die "git is required but not found — install git and re-run"
command -v curl &>/dev/null || die "curl is required but not found — install curl and re-run"

# ── pixi ───────────────────────────────────────────────────────────────────────
if command -v pixi &>/dev/null; then
    step "pixi already installed  ($(pixi --version))"
    if want_update "Update pixi?" "pixi self-update"; then
        step "Updating pixi..."
        pixi self-update || warn "pixi self-update failed; carrying on with this pixi"
    fi
else
    step "Installing pixi..."
    curl -fsSL https://pixi.sh/install.sh | bash
    export PATH="${PIXI_HOME:-$HOME/.pixi}/bin:$PATH"
    command -v pixi &>/dev/null || die "pixi installation failed — open a new terminal and re-run"
fi

# ── updates to what this installer installed ───────────────────────────────────
# Asked on every run, notebooks flag or not, beside the pixi question (before the
# long environment install), and only for a tool the record names that is still
# there. `uv tool upgrade` keeps the tool's requirement set and Python
# as installed (its receipt), so the --with libraries stay.
UV_BIN=$(command -v uv 2>/dev/null || true)
[[ -n "$UV_BIN" || ! -x "$HOME/.local/bin/uv" ]] || UV_BIN="$HOME/.local/bin/uv"
if [[ -n "$UV_BIN" ]] && installed_by_us uv; then
    if want_update "Update uv?" "uv self update"; then
        step "Updating uv..."
        "$UV_BIN" self update || warn "uv self update failed; uv is as it was"
    fi
fi
if [[ -n "$UV_BIN" ]] && installed_by_us marimo \
        && "$UV_BIN" tool list 2>/dev/null | grep -q '^marimo '; then
    if want_update "Update marimo?" "uv tool upgrade marimo"; then
        step "Updating marimo..."
        "$UV_BIN" tool upgrade marimo || warn "uv tool upgrade marimo failed; marimo is as it was"
    fi
fi

# ── the latest release ─────────────────────────────────────────────────────────
# The install is the latest RELEASE, never main's newest commit (user
# 2026-12-01), by the rule `friendchip self-update` moves to: the highest tag that
# is `v` and a dotted version (v1.10.0 above v1.9.0); a pre-release (v1.0.0rc1,
# v1.0.0-beta) never is one. Python's copy of the rule is `latest_release` in
# src/friendchip/cli/self_update.py; the maintainers' test suite holds the two to
# one answer. Empty output: the checkout has no release tag.
latest_release_tag() {
    git -C "$1" tag --list 'v*' --sort=version:refname \
        | grep -E '^v[0-9]+([.][0-9]+)*$' | tail -n 1 || true
}

# Whether dotted version $1 is at or past dotted version $2 (a missing field is 0;
# only the leading digits and dots of each are compared).
version_at_least() {
    local a b i x y
    a=$(printf '%s' "$1" | sed -E 's/^([0-9]+([.][0-9]+)*).*/\1/')
    b=$(printf '%s' "$2" | sed -E 's/^([0-9]+([.][0-9]+)*).*/\1/')
    i=1
    while :; do
        # The trailing dot: `cut` passes a line with no delimiter through whole.
        x=$(printf '%s.' "$a" | cut -d. -f"$i")
        y=$(printf '%s.' "$b" | cut -d. -f"$i")
        [[ -z "$x" && -z "$y" ]] && return 0
        x=${x:-0}; y=${y:-0}
        # `[`, not `[[`: inside `[[` a field such as 08 is read as octal.
        [ "$x" -gt "$y" ] && return 0
        [ "$x" -lt "$y" ] && return 1
        i=$((i + 1))
    done
}

# A re-run on an existing install moves it as `friendchip self-update` does (which
# a checkout of an older release may not have): at or past the latest release it
# changes nothing; behind it, it refuses changed tracked files or a commit of the
# user's own (it never stashes, resets or discards), else checks out the release
# tag, a detached HEAD.
move_to_release() {
    local dir=$1 tag=$2 installed changed own
    installed=$(sed -n -E "s/^__version__[[:space:]]*=[[:space:]]*[\"']([^\"']+)[\"'].*/\1/p" \
        "$dir/src/friendchip/__init__.py" 2>/dev/null || true)
    [[ "$installed" =~ ^[0-9] ]] \
        || die "cannot read the installed version in $dir/src/friendchip/__init__.py"
    if version_at_least "$installed" "${tag#v}"; then
        info "FriendChip is up to date (installed $installed, latest release ${tag#v})"
        return 0
    fi
    # A porcelain line is two status columns and a space, then the path.
    changed=$(git -C "$dir" status --porcelain --untracked-files=no | cut -c4- | tr '\n' ' ')
    [[ -z "$changed" ]] || die "tracked files have changes in $dir (${changed% }): commit, \
stash or discard them yourself, then re-run. Nothing was changed"
    own=$(git -C "$dir" rev-list --count HEAD --not --tags --remotes)
    [[ "$own" == 0 ]] || die "$dir has $own commit(s) in no release and on no remote branch: \
checking out the latest release $tag would leave them behind. Keep them on a branch of your \
own and push it, or drop them yourself, then re-run. Nothing was changed"
    git -C "$dir" -c advice.detachedHead=false checkout --quiet --detach "$tag"
    step "FriendChip $installed -> ${tag#v}: the release tag $tag (a detached HEAD)"
}

NO_RELEASE="FriendChip has no release yet (no v<version> tag on $REPO_URL)"

# ── clone or update ────────────────────────────────────────────────────────────
if [[ -d "$INSTALL_DIR/.git" ]]; then
    step "Updating FriendChip at $INSTALL_DIR..."
    git -C "$INSTALL_DIR" fetch --quiet --tags origin \
        || die "could not fetch the releases into $INSTALL_DIR"
    TAG=$(latest_release_tag "$INSTALL_DIR")
    if [[ -n "$TAG" ]]; then
        move_to_release "$INSTALL_DIR" "$TAG"
    else
        warn "$NO_RELEASE: following main's newest commit instead"
        git -C "$INSTALL_DIR" pull --ff-only
    fi
else
    step "Cloning FriendChip to $INSTALL_DIR..."
    git clone "$REPO_URL" "$INSTALL_DIR"
    TAG=$(latest_release_tag "$INSTALL_DIR")
    if [[ -n "$TAG" ]]; then
        git -C "$INSTALL_DIR" -c advice.detachedHead=false checkout --quiet --detach "$TAG"
        step "Checked out the latest release, $TAG (a detached HEAD; \`git switch main\` returns to development)"
    else
        warn "$NO_RELEASE: installing main's newest commit instead."
        warn "Run the installer again once a release is out to move to it."
    fi
fi

# ── install environments ───────────────────────────────────────────────────────
step "Installing environments (first run downloads several GB; subsequent runs are fast)..."
for env in bioio omnipose tracking; do
    info "→ $env"
    pixi install --manifest-path "$INSTALL_DIR/pixi.toml" -e "$env"
done

# ── marimo (opt-in) ────────────────────────────────────────────────────────────
if [[ "$WITH_NOTEBOOKS" == "1" ]]; then
    if ! command -v uv &>/dev/null; then
        step "Installing uv (marimo is installed as a uv tool)..."
        curl -LsSf https://astral.sh/uv/install.sh | sh
        export PATH="$HOME/.local/bin:$PATH"
        command -v uv &>/dev/null || die "uv installation failed — open a new terminal and re-run"
        record_tool uv
    else
        info "uv already installed  ($(uv --version))"
    fi

    # Never clobber an existing marimo. `uv tool install` REPLACES a tool's requirement set
    # with exactly what it is given (it does not merge), and `uv tool upgrade` has no --with,
    # so there is no "add one package" command — re-running with only our list would silently
    # drop everything else the user had. Point at --sandbox, which needs no tool changes.
    if uv tool list 2>/dev/null | grep -q '^marimo ' && installed_by_us marimo; then
        info "marimo already installed by FriendChip"
    elif uv tool list 2>/dev/null | grep -q '^marimo '; then
        warn "marimo is already installed as a uv tool — leaving it untouched."
        info "Launch notebooks with ${CYAN}--sandbox${NC}; it provisions them from the template's"
        info "own PEP 723 header and ignores the tool environment, so nothing needs adding:"
        info "  ${CYAN}marimo edit --sandbox <exp>/explore.py${NC}"
        info ""
        info "To instead put FriendChip's libraries in the tool env, re-run ${CYAN}uv tool install${NC}"
        info "with your ${BOLD}full${NC} desired set — it replaces rather than merges, and your"
        info "current set is listed in:"
        info "  ${CYAN}${HOME}/.local/share/uv/tools/marimo/uv-receipt.toml${NC}"
        info "adding: $MARIMO_SPEC$(printf ' %s' "${MARIMO_PKGS[@]}")"
    else
        step "Installing marimo as a global uv tool..."
        # Build --with args as an array: the specs contain [extras] brackets, which must not
        # be glob-expanded or word-split by an unquoted command substitution.
        _with_args=()
        for _pkg in "${MARIMO_PKGS[@]}"; do _with_args+=(--with "$_pkg"); done
        uv tool install "$MARIMO_SPEC" --python 3.14 "${_with_args[@]}"
        record_tool marimo
        info "Launch a notebook with: ${CYAN}marimo edit <exp>/explore.py${NC}"
    fi
fi

write_launcher

# ── PATH ───────────────────────────────────────────────────────────────────────
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
    if [[ "${SHELL:-}" == */zsh ]]; then RC="$HOME/.zshrc"; else RC="$HOME/.bashrc"; fi
    printf '\n# FriendChip\nexport PATH="%s:$PATH"\n' "$BIN_DIR" >> "$RC"
    warn "Added $BIN_DIR to PATH in $RC"
    warn "Run: source $RC  (or open a new terminal)"
fi

# ── done ───────────────────────────────────────────────────────────────────────
echo
echo -e "${GREEN}${BOLD}Done.${NC}  Run: ${CYAN}friendchip --help${NC}"
