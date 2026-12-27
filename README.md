# blood-zsh

Port of [`zsh-autosuggestions`](https://github.com/zsh-users/zsh-autosuggestions) and [`zsh-syntax-highlighting`](https://github.com/zsh-users/zsh-syntax-highlighting) to [Blood](https://github.com/anomalyco/blood), shipped as a zsh loadable module.

## Vision

Fish-style autosuggestions and live syntax highlighting for zsh, computed in Blood and called in-process from ZLE on every keystroke, with no forks and little shell code. The goal is behaviour parity with the pure-zsh plugins at lower per-keystroke latency.

## Speed

<!-- bench: written by bench/charts/charts.py -->
<picture>
  <source media="(prefers-color-scheme: dark) and (max-width: 767px)" srcset="docs/assets/keystroke-narrow-dark.svg">
  <source media="(prefers-color-scheme: light) and (max-width: 767px)" srcset="docs/assets/keystroke-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/keystroke-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/keystroke-light.svg">
  <img src="docs/assets/keystroke-light.svg" alt="Median and 95th percentile in milliseconds. Every key: blood-zsh 0.17 and 0.23, both originals 1.6 and 2.7, 9.4× faster. A new suggestion: blood-zsh 0.21 and 0.46, both originals 2.3 and 2.7, 11× faster. Along a suggestion: blood-zsh 0.16 and 0.19, both originals 0.71 and 1.6, 4.5× faster. No suggestion any more: blood-zsh 0.53 and 0.58, both originals 1.5 and 2.6, 2.8× faster. Every key: blood-zsh 0.17 and 0.23, zsh-syntax-highlighting 0.75 and 1.6, 4.4× faster. Every key: blood-zsh 0.17 and 0.23, zsh-autosuggestions 0.85 and 1.1, 4.9× faster. Along a suggestion: blood-zsh 0.16 and 0.19, zsh-autosuggestions 0.10 and 0.11, 1.6× slower.">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark) and (max-width: 767px)" srcset="docs/assets/history-narrow-dark.svg">
  <source media="(prefers-color-scheme: light) and (max-width: 767px)" srcset="docs/assets/history-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/history-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/history-light.svg">
  <img src="docs/assets/history-light.svg" alt="Median milliseconds, blood-zsh against zsh-autosuggestions alone. Until a new suggestion shows: 1,000 entries, 0.20 against 1.2, 5.8× faster; 10,000 entries, 0.21 against 1.6, 7.4× faster; 100,000 entries, 0.22 against 5.3, 24× faster. The first key without a match: 1,000 entries, 0.19 against 0.92, 4.9× faster; 10,000 entries, 0.53 against 0.95, 1.8× faster; 100,000 entries, 4.1 against 1.0, 4.1× slower.">
</picture>

<details>
<summary>The numbers</summary>

| | blood-zsh p50 / p95 | original p50 / p95 | difference |
|---|--:|--:|--:|
| every key, vs both originals | 0.17 / 0.23 ms | 1.6 / 2.7 ms | 9.4× faster |
| a new suggestion, vs both originals | 0.21 / 0.46 ms | 2.3 / 2.7 ms | 11× faster |
| along a suggestion, vs both originals | 0.16 / 0.19 ms | 0.71 / 1.6 ms | 4.5× faster |
| no suggestion any more, vs both originals | 0.53 / 0.58 ms | 1.5 / 2.6 ms | 2.8× faster |
| every key, vs zsh-syntax-highlighting | 0.17 / 0.23 ms | 0.75 / 1.6 ms | 4.4× faster |
| every key, vs zsh-autosuggestions | 0.17 / 0.23 ms | 0.85 / 1.1 ms | 4.9× faster |
| along a suggestion, vs zsh-autosuggestions | 0.16 / 0.19 ms | 0.10 / 0.11 ms | 1.6× slower |
| a new prompt, vs both originals | 0.77 / 0.84 ms | 5.7 / 5.9 ms | 7.3× faster |
| a new prompt, vs zsh-syntax-highlighting | 0.77 / 0.84 ms | 0.55 / 0.58 ms | 1.4× slower |

Apple M5 Pro, macOS 27.2.1, zsh 5.9. 4,722 keys, 40 commands typed key by key.

</details>
<!-- /bench -->

Where the original wins: if you use `zsh-autosuggestions` alone and only type along a suggestion, it does less than this module, which highlights the line as well. And it looks suggestions up in the background, so the first key that nothing in the history starts with does not wait for the search. With 100,000 entries, that one key takes a few milliseconds here. A new prompt takes a little longer than with `zsh-syntax-highlighting` alone.

Measured with `scripts/bench.sh`; [docs/architecture.md](docs/architecture.md#benchmarks) says how.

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
scripts/conformance.sh      # compares the highlighter with the original (downloads it once)
```

To try the module in a throwaway shell, build it and source the glue:

```sh
scripts/build.sh
zsh -f                      # then, inside it:
source zsh/blood-zsh.zsh    # type something; `blood-zsh-unload` stops it
```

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

## Syntax highlighting

The line is coloured as you type, with the rules and default colours of the original's `main` highlighter: commands by whether they exist, builtins, functions and aliases, strings, paths, options, redirections, and the insides of substitutions. On all 270 of the original's own test cases it gives the same regions in the same order. Load one of the two plugins, not both.

These settings keep their names:

- `ZSH_HIGHLIGHT_STYLES`, with the same keys. Set only what you want to change, after the `source` line: `ZSH_HIGHLIGHT_STYLES[command]=fg=blue`.
- `ZSH_HIGHLIGHT_MAXLENGTH`, a plain number
- `ZSH_HIGHLIGHT_DIRS_BLACKLIST`

Plugins that call the original's function `_zsh_highlight`, such as `zsh-history-substring-search`, work too.

Differences from `zsh-syntax-highlighting` 0.8.0:

- Only its default highlighter, `main`, exists. `ZSH_HIGHLIGHT_HIGHLIGHTERS` is ignored: `brackets`, `pattern`, `regexp`, `cursor`, `root` and `line` are not ported.
- The default colours are not written to `ZSH_HIGHLIGHT_STYLES`, so the array holds only your own settings.
- Your `zsh_directory_name` function is never called: `~[name]` is not looked up while you type.
- Text that would keep zsh's own parser busy for minutes or crash it, such as thousands of nested brackets, gets no colours. Nor does a line that grows without end, such as aliases that each stand for two others. The original hangs or crashes there.
- In a very long buffer, only the 100 rows above the cursor and below it (or a screen, if that is more) have entries in `region_highlight`.
- A buffer of more than about 45 KB gets no colours if it has a `$(...)` or the like: zsh's parser could overflow its stack on such a text. The original takes many seconds there.
- A few rare mistakes of the original are not copied; [docs/architecture.md](docs/architecture.md#syntax-highlighting) lists them.

The parts taken from the original plugins are listed with their licences in [NOTICE](NOTICE).

Pinned versions live in [`toolchain/versions.env`](toolchain/versions.env).

## Milestone status

| Milestone | Status |
| --- | --- |
| M1 Scaffold: agent-first repo, pins, scripts, CI skeleton | done |
| M2 Minimal `zmodload` module reading/writing the ZLE buffer | done |
| M3 Autosuggestions + PTY tests | done |
| M4 Syntax highlighting + PTY tests + benchmarks vs pure zsh | done |
