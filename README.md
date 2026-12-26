# blood-zsh

Port of [`zsh-autosuggestions`](https://github.com/zsh-users/zsh-autosuggestions) and [`zsh-syntax-highlighting`](https://github.com/zsh-users/zsh-syntax-highlighting) to [Blood](https://github.com/anomalyco/blood), shipped as a zsh loadable module.

## Vision

Fish-style autosuggestions and live syntax highlighting for zsh, computed in Blood and called in-process from ZLE on every keystroke, with no forks and little shell code. The goal is behaviour parity with the pure-zsh plugins at lower per-keystroke latency.

## Architecture

```
ZLE keystroke -> zsh glue (hook, accept keys) -> blood_zsh.so (thin C shim) -> Blood staticlib (pure core)
                                                       |                          |
                                             zsh API: BUFFER, history,       suggestion + highlight
                                             POSTDISPLAY, region_highlight   computation only
```

Details: [docs/architecture.md](docs/architecture.md). Agent rules: [AGENTS.md](AGENTS.md).

## Quickstart

```sh
# Blood 0.0.23 (macOS arm64) on PATH, e.g. ~/.local/bin/blood
scripts/check.sh
scripts/test.sh
```

To try the module in a throwaway shell, build it and source the glue:

```sh
scripts/build.sh
zsh -f                      # then, inside it:
source zsh/blood-zsh.zsh    # type something; `blood-zsh-unload` stops it
```

The first word is underlined until M4 brings real highlighting.

## Autosuggestions

As you type, the rest of the newest history entry that starts with your line appears in grey. The keys are those of `zsh-autosuggestions`: at the end of the line, right arrow or `^E` accepts it all, and a forward-word key (`Alt-f`) accepts one word. Load one of the two plugins, not both.

The widgets keep their names, so existing `bindkey` lines work: `autosuggest-accept`, `autosuggest-execute`, `autosuggest-clear`, `autosuggest-fetch`, `autosuggest-enable`, `autosuggest-disable` and `autosuggest-toggle`. So do these settings:

- `ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE`
- `ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE`
- `ZSH_AUTOSUGGEST_HISTORY_IGNORE`
- `ZSH_AUTOSUGGEST_{ACCEPT,PARTIAL_ACCEPT,EXECUTE,CLEAR}_WIDGETS`

Differences from `zsh-autosuggestions` v0.7.1:

- Only its default strategy, `history`, exists. `ZSH_AUTOSUGGEST_STRATEGY` is ignored: `match_prev_cmd` and `completion` are not ported.
- Suggestions are always computed synchronously, so `ZSH_AUTOSUGGEST_USE_ASYNC` has no effect.
- Only three of ZLE's hooks and the widgets that accept, complete or abandon the line are wrapped. `ZSH_AUTOSUGGEST_IGNORE_WIDGETS`, `ZSH_AUTOSUGGEST_MANUAL_REBIND` and `ZSH_AUTOSUGGEST_ORIGINAL_WIDGET_PREFIX` therefore have no effect.
- After every key, the suggestion belongs to the current line. Upstream leaves an outdated one after `yank`, and sometimes after keys that arrive in a burst.
- Upstream hides the suggestion while a widget runs. Here a widget that changes the line and redraws it with `zle -R` shows the old suggestion until it returns, though no key accepts it.
- With `ZSH_AUTOSUGGEST_HISTORY_IGNORE` set, entries longer than 1,024 characters are never suggested, because zsh's pattern matcher can crash the shell on long text.

The parts taken from `zsh-autosuggestions` are listed with their licence in [NOTICE](NOTICE).

Pinned versions live in [`toolchain/versions.env`](toolchain/versions.env).

## Milestone status

| Milestone | Status |
| --- | --- |
| M1 Scaffold: agent-first repo, pins, scripts, CI skeleton | done |
| M2 Minimal `zmodload` module reading/writing the ZLE buffer | done |
| M3 Autosuggestions + PTY tests | done |
| M4 Syntax highlighting + PTY tests + benchmarks vs pure zsh | planned |
