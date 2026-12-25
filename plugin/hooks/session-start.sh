#!/bin/sh
# SessionStart: when the session opens in a FriendChip experiment or study
# directory, directly above one or more experiments or studies, or under the user's system
# description (lab-biology.md), say so, name the friendchip skill, and name that
# description or its absence. In a crowded skill list the model did not pick the
# skill from its description alone, even in an experiment directory.
# Reads only; prints nothing when nothing matches; never fails the session.
#
# Looks in the working directory and each of its ancestors, then one level down for
# experiment configs and study registries. Never a recursive search: a
# session may open at the root of a slow network share.

dir=${PWD:-$(pwd)}

# A FriendChip checkout holds a demo config (examples/); that is not an experiment,
# and the developer has the repo's own instructions. Quiet anywhere inside a
# checkout, its root or any directory under it.
d=$dir
while :; do
    [ -f "$d/pixi.toml" ] && [ -d "$d/src/friendchip" ] && exit 0
    [ "$d" = "/" ] && break
    d=$(dirname "$d")
done

found=""
kind=""
d=$dir
while :; do
    if [ -f "$d/friendchip_config.json" ]; then
        found=$d; kind="a FriendChip experiment directory"; break
    fi
    if [ -f "$d/friendchip_study.json" ]; then
        found=$d; kind="a FriendChip study directory"; break
    fi
    [ "$d" = "/" ] && break
    d=$(dirname "$d")
done

# The user's system description: the nearest lab-biology.md at or above $dir.
bio=""
d=$dir
while :; do
    if [ -f "$d/lab-biology.md" ]; then bio="$d/lab-biology.md"; break; fi
    [ "$d" = "/" ] && break
    d=$(dirname "$d")
done

if [ -z "$found" ]; then
    n=0
    for f in "$dir"/*/friendchip_config.json; do
        [ -f "$f" ] || continue
        n=$((n + 1))
    done
    ns=0
    for f in "$dir"/*/friendchip_study.json; do
        [ -f "$f" ] || continue
        ns=$((ns + 1))
    done
    held=""
    [ "$n" -gt 0 ] && held="$n FriendChip experiment(s)"
    if [ "$ns" -gt 0 ]; then
        [ -n "$held" ] && held="$held and "
        if [ "$ns" -eq 1 ]; then held="${held}1 FriendChip study"
        else held="$held$ns FriendChip studies"; fi
    fi
    if [ -n "$held" ]; then
        found=$dir; kind="a directory holding $held"
    elif [ -n "$bio" ]; then
        found=$(dirname "$bio"); kind="a FriendChip project directory"
    else
        exit 0
    fi
fi

# JSON-escape a path (backslashes and double quotes).
esc() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }

# The FriendChip checkout(s) the experiment's stage reports were written from
# (`process.manifest`), EVERY distinct one, newest report first. Naming
# only the newest would send the next session to whatever copy last ran a stage,
# often a development worktree on an unmerged branch. A manifest absent here came
# with a copy of the experiment: named, never offered as runnable. A checkout that
# is a linked git worktree (`.git` is a file) is flagged as a likely development
# copy. A report older than the record names none: say nothing.
#
# A shared install this account cannot write (install.sh --shared: the checkout beside
# its own bin/) refuses a plain `pixi run`; its launcher is the way in. The test is
# the one the CLI makes (`is_read_only`, `shared_prefix` in io/install.py).
shared_launcher() {
    root=$(dirname "$1")
    writes=$root
    [ -d "$root/.pixi" ] && writes=$root/.pixi
    prefix=$(dirname "$root")
    if [ ! -w "$writes" ] && [ -f "$prefix/bin/pixi" ] && [ -f "$prefix/bin/friendchip" ]; then
        printf '%s' "$prefix/bin/friendchip"
    fi
}

checkout=""
launcher=""
seen=""
n=0
listed=""
first_ok=""
if [ -f "$found/friendchip_config.json" ] && [ -d "$found/.friendchip/reports" ]; then
    for f in $(cd "$found/.friendchip/reports" && ls -t -- *.json 2>/dev/null); do
        m=$(sed -n 's/^ *"manifest": *"\([^"]*\)".*/\1/p' "$found/.friendchip/reports/$f" 2>/dev/null | head -n 1)
        [ -n "$m" ] || continue
        case "|$seen|" in *"|$m|"*) continue ;; esac
        seen="$seen|$m"
        n=$((n + 1))
        if [ ! -f "$m" ]; then
            tag=" (NOT on this machine)"
        elif [ -f "$(dirname "$m")/.git" ]; then
            tag=" (a linked git worktree: likely a development copy)"
            [ -n "$first_ok" ] || first_ok=$m
        else
            tag=""
            launcher=$(shared_launcher "$m")
            [ -z "$launcher" ] || tag=" (a shared install this account cannot write: run it as \`$(esc "$launcher") ...\`, never with pixi run)"
            [ -n "$first_ok" ] || first_ok=$m
        fi
        if [ -n "$listed" ]; then listed="$listed; "; fi
        listed="$listed$(esc "$m")$tag"
    done
fi
if [ "$n" -eq 1 ] && [ -n "$launcher" ]; then
    checkout=" Its stage reports were written from the FriendChip checkout $listed. That command picks the environment itself."
elif [ "$n" -eq 1 ] && [ -n "$first_ok" ]; then
    checkout=" Its stage reports were written from the FriendChip checkout $listed: run the CLI with \`pixi run --manifest-path $(esc "$first_ok") -e bioio friendchip ...\` (the stage's own env for a processing stage)."
    case "$listed" in *"worktree"*)
        checkout="$checkout Ask the user before running a processing stage from a development copy." ;;
    esac
elif [ "$n" -eq 1 ]; then
    checkout=" Its stage reports name the FriendChip checkout $listed, which came with a copy of the experiment: do not use it; ask the user where their checkout is."
elif [ "$n" -gt 1 ] && [ -n "$first_ok" ]; then
    checkout=" Its stage reports were written from more than one FriendChip checkout, newest first: $listed. Any of them present here can run the read-only \`pixi run --manifest-path <checkout>/pixi.toml -e bioio friendchip status ...\` (a shared install: its own command, named beside it); ask the user which checkout to use before running any processing stage."
elif [ "$n" -gt 1 ]; then
    checkout=" Its stage reports name more than one FriendChip checkout, none on this machine: $listed. Do not use them; ask the user where their checkout is."
fi

if [ -n "$bio" ]; then
    about="The user's system description is $(esc "$bio"): read all of it before interpreting any result."
else
    about="No system description (lab-biology.md) was found here or above: before interpreting any result, offer to write one with the user (the skill's references/system-description.md)."
fi

printf '{"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":"This session is in %s (%s). Before saying what state it is in, running anything, or reading its outputs, invoke the friendchip:friendchip skill: `friendchip status` is the only reliable answer to what finished, and the report files alone are not.%s %s"}}\n' "$kind" "$(esc "$found")" "$checkout" "$about"
exit 0
