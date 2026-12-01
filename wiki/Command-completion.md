# Command: `completion`

```bash
pixi run -e bioio friendchip completion zsh    # or: bash
```

Prints a shell completion script, so Tab after `friendchip` lists every command, the flags of the
command you are typing, and the words a stage argument takes (`verify <stage>`,
`validate --stage`, `batch <stage|pipeline>`). The script is generated from the CLI's own argument
parser each time it is printed: a command or flag added to FriendChip completes once you
regenerate it.

## Why it is needed

FriendChip runs through pixi, and in `pixi run -e bioio friendchip <Tab>` the shell asks **pixi**
what comes next. Pixi answers with its own task names (`bio2tiff`, `configure`, `segment`, `track`,
`test`, ...) at every position, which is why most stages, `accessory_masks` and `optical_flow`
among them, never appeared. The script registers a completer for `friendchip` and wraps pixi's:
once `friendchip` appears after `pixi run` (or `pixi exec`), the words from there on are completed
by FriendChip; every other pixi completion stays pixi's.

## Installing it

Write the script once, then source it from your shell's startup file **after** pixi's own
completion is loaded (and, in zsh, after `compinit`):

```bash
# zsh
pixi run --manifest-path /path/to/FriendChip/pixi.toml -e bioio \
    friendchip completion zsh > ~/.cache/friendchip-completion.zsh
echo 'source ~/.cache/friendchip-completion.zsh' >> ~/.zshrc

# bash
pixi run --manifest-path /path/to/FriendChip/pixi.toml -e bioio \
    friendchip completion bash > ~/.cache/friendchip-completion.bash
echo 'source ~/.cache/friendchip-completion.bash' >> ~/.bashrc
```

Sourcing a file is instant; `source <(pixi run ... friendchip completion zsh)` in the startup
file works too, but starts pixi every time a shell opens.

It completes `friendchip ...` typed as a command (inside `pixi shell -e <env>`) and
`pixi run [--manifest-path ...] -e <env> friendchip ...`. Without pixi's completion loaded, only
the first form completes.

**Regenerate after upgrading FriendChip.** The script is a snapshot of the commands of the
FriendChip that printed it; its first line names that version.

Related: [[Command describe]] lists the same commands and flags as JSON.
