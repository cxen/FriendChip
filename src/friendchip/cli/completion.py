"""`friendchip completion zsh|bash`: a shell completion script, read off the parser.

Tab after ``friendchip`` listed nothing FriendChip knows: no completion shipped,
and under ``pixi run -e <env> friendchip <Tab>`` the shell asks pixi, which offers
its own task names at every position. The script printed here is
generated from ``build_parser()`` each time, so a command, flag or stage added to
the CLI completes without anyone editing a list.

It completes ``friendchip`` typed as a command (inside ``pixi shell -e <env>``)
and ``pixi run [...] friendchip`` / ``pixi exec [...] friendchip``: it wraps
pixi's own completer (``_pixi``) and hands the words from ``friendchip`` on to
FriendChip's, leaving every other pixi completion to pixi. So it is sourced
AFTER pixi's completion.

Reads no experiment and imports no runner: like ``describe``, it must run on a
login node whose numpy cannot import.
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass, field
from pathlib import Path

#: The shells a script is generated for.
SHELLS: tuple[str, ...] = ("zsh", "bash")

#: How many characters of an argument's help a completion menu shows.
_HELP_CHARS = 70


@dataclass(frozen=True)
class _Option:
    flags: tuple[str, ...]
    help: str
    takes_value: bool
    choices: tuple[str, ...] = ()
    is_path: bool = False


@dataclass(frozen=True)
class _Command:
    name: str
    help: str
    options: tuple[_Option, ...] = ()
    #: Words the first positional argument may be, when it has a fixed set.
    positional_choices: tuple[str, ...] = ()
    #: Whether a positional argument takes a path (or anything: files offered).
    positional_files: bool = False
    subcommands: tuple[_Command, ...] = field(default_factory=tuple)


def _short_help(text: str | None) -> str:
    """One line of an argument's help: its first sentence, cut to fit a menu."""
    if not text or text is argparse.SUPPRESS:
        return ""
    text = re.sub(r"%\([a-z_]+\)s", "", text).replace("%%", "%")
    text = " ".join(text.split())
    first = re.split(r"(?<=[.;:])\s", text, maxsplit=1)[0].rstrip(".;:")
    if len(first) > _HELP_CHARS:
        first = first[: _HELP_CHARS - 1].rstrip() + "…"
    return first


def _is_path(action: argparse.Action) -> bool:
    return action.type is Path or isinstance(action.default, Path)


def _subparsers(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    return next(
        (a for a in parser._actions if isinstance(a, argparse._SubParsersAction)),
        None,
    )


def _command(
    name: str,
    help_text: str | None,
    parser: argparse.ArgumentParser,
    positional_hints: dict[str, tuple[str, ...]],
) -> _Command:
    options: list[_Option] = []
    choices: tuple[str, ...] = ()
    files = False
    for action in parser._actions:
        if isinstance(action, (argparse._HelpAction, argparse._SubParsersAction)):
            continue
        if action.option_strings:
            options.append(
                _Option(
                    flags=tuple(action.option_strings),
                    help=_short_help(action.help),
                    takes_value=action.nargs != 0,
                    choices=tuple(str(c) for c in action.choices or ()),
                    is_path=_is_path(action),
                )
            )
        elif not choices and not files:
            if action.choices:
                choices = tuple(str(c) for c in action.choices)
            elif name in positional_hints:
                choices = positional_hints[name]
            else:
                files = True
    sub = _subparsers(parser)
    helps = {a.dest: a.help for a in sub._choices_actions} if sub else {}
    return _Command(
        name=name,
        help=_short_help(help_text),
        options=tuple(options),
        positional_choices=choices,
        positional_files=files,
        subcommands=tuple(
            _command(n, helps.get(n), p, {}) for n, p in sub.choices.items()
        )
        if sub
        else (),
    )


def command_tree(parser: argparse.ArgumentParser) -> list[_Command]:
    """Every subcommand of the CLI, its flags and its positional words, in parser order.

    Args:
        parser: The CLI's parser (`cli.main.build_parser()`).
    """
    from friendchip.batch import batch_targets

    sub = _subparsers(parser)
    if sub is None:
        return []
    helps = {a.dest: a.help for a in sub._choices_actions}
    # `batch` takes a stage name, an alias or `pipeline`, checked by batch itself
    # (a parser `choices` would replace its message naming what it accepts).
    hints = {"batch": tuple(batch_targets())}
    return [_command(n, helps.get(n), p, hints) for n, p in sub.choices.items()]


# ── zsh ──────────────────────────────────────────────────────────────────────


def _zq(text: str) -> str:
    """*text* as one single-quoted zsh word."""
    return "'" + text.replace("'", "'\\''") + "'"


def _zsh_help(text: str) -> str:
    return text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _zsh_option_specs(option: _Option) -> list[str]:
    exclusive = f"({' '.join(option.flags)})" if len(option.flags) > 1 else ""
    if not option.takes_value:
        action = ""
    elif option.choices:
        action = f":value:({' '.join(option.choices)})"
    elif option.is_path:
        action = ":path:_files"
    else:
        action = ":value: "
    return [
        _zq(f"{exclusive}{flag}[{_zsh_help(option.help)}]{action}")
        for flag in option.flags
    ]


def _zsh_describe(commands: tuple[_Command, ...] | list[_Command], label: str) -> str:
    entries = " ".join(
        _zq(f"{c.name.replace(':', chr(92) + ':')}:{c.help}") for c in commands
    )
    return f"local -a _fc_cmds; _fc_cmds=({entries}); _describe -t commands {_zq(label)} _fc_cmds"


def _zsh_arguments(command: _Command) -> str:
    specs = [s for o in command.options for s in _zsh_option_specs(o)]
    if command.positional_choices:
        specs.append(_zq(f"1:{command.name}:({' '.join(command.positional_choices)})"))
    elif command.positional_files:
        specs.append(_zq("*:file:_files"))
    return "_arguments -s " + " ".join(specs) if specs else "_files"


def _zsh_case(
    commands: list[_Command] | tuple[_Command, ...], indent: str
) -> list[str]:
    lines = [f"{indent}case ${{words[1]}} in"]
    for command in commands:
        lines.append(f"{indent}  ({command.name})")
        if command.subcommands:
            lines += [
                f"{indent}    if (( CURRENT == 2 )); then",
                f"{indent}      {_zsh_describe(command.subcommands, command.name + ' command')}",
                f"{indent}      return",
                f"{indent}    fi",
                f'{indent}    words=("${{(@)words[2,-1]}}"); (( CURRENT-- ))',
                *_zsh_case(command.subcommands, indent + "    "),
            ]
        else:
            lines.append(f"{indent}    {_zsh_arguments(command)}")
        lines.append(f"{indent}    ;;")
    lines.append(f"{indent}esac")
    return lines


def zsh_script(commands: list[_Command], version: str) -> str:
    """The zsh completion script for *commands*.

    Args:
        commands: `command_tree()` of the CLI's parser.
        version: The FriendChip version named in the script's header.
    """
    body = [
        f"# zsh completion for friendchip, generated by `friendchip completion zsh`"
        f" (FriendChip {version}).",
        "# Source it after compinit and pixi's completion: it also completes",
        "# `pixi run [...] friendchip`. Regenerate after upgrading FriendChip.",
        "",
        "_friendchip() {",
        "  if (( CURRENT == 2 )); then",
        f"    {_zsh_describe(commands, 'friendchip command')}",
        "    return",
        "  fi",
        '  words=("${(@)words[2,-1]}"); (( CURRENT-- ))',
        *_zsh_case(commands, "  "),
        "}",
        "",
        "# `pixi run|exec [...] friendchip ...`: FriendChip's words go to",
        "# _friendchip, everything else stays with pixi's own completer.",
        "_friendchip_pixi() {",
        "  local at=${words[(i)friendchip]}",
        "  if (( at < CURRENT )) && [[ ${words[2]} == (run|exec) ]]; then",
        '    words=("${(@)words[at,-1]}"); (( CURRENT -= at - 1 ))',
        "    _friendchip",
        "  elif (( $+functions[_pixi] )); then",
        '    _pixi "$@"',
        "  fi",
        "}",
        "",
        "if (( $+functions[compdef] )); then",
        "  compdef _friendchip friendchip",
        "  (( $+functions[_pixi] )) && compdef _friendchip_pixi pixi",
        "fi",
        "",
    ]
    return "\n".join(body)


# ── bash ─────────────────────────────────────────────────────────────────────


def _bq(text: str) -> str:
    """*text* as one single-quoted bash word."""
    return "'" + text.replace("'", "'\\''") + "'"


def _flatten(commands: list[_Command], prefix: str = "") -> list[tuple[str, _Command]]:
    out: list[tuple[str, _Command]] = []
    for command in commands:
        key = f"{prefix}{command.name}"
        out.append((key, command))
        out += _flatten(list(command.subcommands), key + " ")
    return out


def bash_script(commands: list[_Command], version: str) -> str:
    """The bash completion script for *commands*.

    Args:
        commands: `command_tree()` of the CLI's parser.
        version: The FriendChip version named in the script's header.
    """
    flat = _flatten(commands)
    names = " ".join(c.name for c in commands)
    lines = [
        f"# bash completion for friendchip, generated by `friendchip completion bash`"
        f" (FriendChip {version}).",
        "# Source it after pixi's completion: it also completes",
        "# `pixi run [...] friendchip`. Regenerate after upgrading FriendChip.",
        "",
        "_friendchip() {",
        '  local cur="${COMP_WORDS[COMP_CWORD]}" prev="${COMP_WORDS[COMP_CWORD-1]}"',
        "  local key words opts=''",
        "  COMPREPLY=()",
        "  if (( COMP_CWORD == 1 )); then",
        f'    COMPREPLY=($(compgen -W {_bq(names)} -- "$cur")); return',
        "  fi",
        '  key="${COMP_WORDS[1]}"',
        "  case $key in",
    ]
    for key, command in flat:
        if command.subcommands:
            subs = " ".join(c.name for c in command.subcommands)
            lines += [
                f"    {_bq(key)})",
                "      if (( COMP_CWORD == 2 )); then",
                f'        COMPREPLY=($(compgen -W {_bq(subs)} -- "$cur")); return',
                "      fi",
                '      key="$key ${COMP_WORDS[2]}" ;;',
            ]
    lines += ["  esac", "  case $prev in"]
    value_cases: dict[str, list[str]] = {}
    for key, command in flat:
        for option in command.options:
            if not option.takes_value:
                continue
            words = " ".join(option.choices)
            for flag in option.flags:
                value_cases.setdefault(flag, []).append(
                    f"        {_bq(key)}) "
                    + (
                        f'COMPREPLY=($(compgen -W {_bq(words)} -- "$cur")); return ;;'
                        if words
                        else "return ;;"
                    )
                )
    for flag, arms in value_cases.items():
        lines += [f"    {flag})", "      case $key in", *arms, "      esac ;;"]
    lines += ["  esac", "  case $key in"]
    for key, command in flat:
        flags = " ".join(f for o in command.options for f in o.flags)
        words = " ".join(command.positional_choices)
        lines.append(f"    {_bq(key)}) opts={_bq(flags)}; words={_bq(words)} ;;")
    lines += [
        "  esac",
        "  if [[ $cur == -* ]]; then",
        '    COMPREPLY=($(compgen -W "$opts" -- "$cur"))',
        "  elif [[ -n $words ]]; then",
        '    COMPREPLY=($(compgen -W "$words" -- "$cur"))',
        "  fi",
        "}",
        "",
        "# `pixi run|exec [...] friendchip ...`: FriendChip's words go to",
        "# _friendchip, everything else stays with pixi's own completer.",
        "_friendchip_pixi() {",
        "  local i",
        "  for (( i = 2; i < COMP_CWORD; i++ )); do",
        "    if [[ ${COMP_WORDS[i]} == friendchip ]] && [[ ${COMP_WORDS[1]} == run || ${COMP_WORDS[1]} == exec ]]; then",
        '      COMP_WORDS=("${COMP_WORDS[@]:i}"); (( COMP_CWORD -= i ))',
        "      _friendchip; return",
        "    fi",
        "  done",
        '  declare -F _pixi >/dev/null && _pixi "$@"',
        "}",
        "",
        "complete -o default -F _friendchip friendchip",
        "declare -F _pixi >/dev/null && complete -o default -F _friendchip_pixi pixi",
        "",
    ]
    return "\n".join(lines)


def completion_script(shell: str, parser: argparse.ArgumentParser) -> str:
    """The completion script for *shell*, generated from *parser*.

    Args:
        shell: One of `SHELLS`.
        parser: The CLI's parser (`cli.main.build_parser()`).
    """
    from friendchip import __version__

    commands = command_tree(parser)
    if shell == "zsh":
        return zsh_script(commands, __version__)
    if shell == "bash":
        return bash_script(commands, __version__)
    raise ValueError(
        f"no completion for {shell!r}; expected one of {', '.join(SHELLS)}"
    )
