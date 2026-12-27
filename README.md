# blood-zsh

Suggestions from your history and colours for your command line, as you type. This is a port of [`zsh-autosuggestions`](https://github.com/zsh-users/zsh-autosuggestions) and [`zsh-syntax-highlighting`](https://github.com/zsh-users/zsh-syntax-highlighting) to [Blood](https://github.com/anomalyco/blood), as one native zsh module.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/demo-dark.svg">
  <img src="docs/assets/demo-light.svg" width="600" alt="Four command lines. Commands are green, strings and keywords yellow, existing files underlined. The unknown command gti is red. After git com, the rest of an earlier git commit command follows in grey.">
</picture>

The two originals are written in zsh and run as shell code on every key. Here the work is done by compiled code inside of the shell's own process, which makes it faster. The colours and keys are the same, and most settings work unchanged.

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

Apple M5 Pro, macOS 27.2.1, zsh 5.9. 10,000 history entries. 4,722 keys, 40 commands typed key by key.

</details>
<!-- /bench -->

Where the original wins: if you use `zsh-autosuggestions` alone and only type along a suggestion, it does less than this module, which highlights the line as well. And it looks suggestions up in the background, so the first key that nothing in the history starts with does not wait for the search. With 100,000 entries, that one key takes a few milliseconds here. A new prompt takes a little longer than with `zsh-syntax-highlighting` alone.

Measured with `scripts/bench.sh`; [docs/architecture.md](docs/architecture.md#benchmarks) says how.

## Install

You need:

- a Mac with Apple silicon
- the zsh that comes with macOS, `/bin/zsh`, in version 5.9. Homebrew's zsh does not work, because the module fits only this one. Tested on macOS 15 and 27.
- Apple's command line tools: `xcode-select --install`

There are no ready-made downloads yet, so build it. The first time, this downloads the Blood compiler (130 MB) and zsh's source into `.cache/` in the clone, and takes about a minute:

```sh
git clone https://github.com/snirsh/blood-zsh.git ~/.blood-zsh
~/.blood-zsh/scripts/build.sh
```

To try it without changing anything, start a shell without your settings:

```sh
/bin/zsh -f
```

and load the module in it:

```sh
source ~/.blood-zsh/zsh/blood-zsh.zsh
```

Now type something. This shell has no history yet, so run a command or two to get suggestions. `exit` brings you back.

To keep it, remove the two original plugins from your `~/.zshrc`, and put this line at its end:

```sh
source ~/.blood-zsh/zsh/blood-zsh.zsh
```

Leave the clone where it is, because the module is loaded from there. Plugin managers are not supported yet, as the module has to be built first.

**Update:** `git -C ~/.blood-zsh pull && ~/.blood-zsh/scripts/build.sh`, then open a new shell.

**Stop** in the current shell: `blood-zsh-unload`.

**Uninstall:** remove the line from `~/.zshrc`, then delete `~/.blood-zsh`. The Blood compiler also leaves a cache in `~/.cache/blood`.

## Autosuggestions

As you type, the rest of the newest history entry that starts with your line appears in grey. The keys are those of `zsh-autosuggestions`: at the end of the line, right arrow or `^E` accepts it all, and a forward-word key (`Alt-f`) accepts one word. Do not load the original as well.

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

The line is coloured as you type, with the rules and default colours of the original's `main` highlighter: commands by whether they exist, builtins, functions and aliases, strings, paths, options, redirections, and the insides of substitutions. On all 270 of the original's own test cases, three of them adapted, it gives the same regions in the same order. Do not load the original as well.

These settings keep their names:

- `ZSH_HIGHLIGHT_STYLES`, with the same keys. Set only what you want to change, after the `source` line: `ZSH_HIGHLIGHT_STYLES[command]=fg=blue`.
- `ZSH_HIGHLIGHT_MAXLENGTH`, a plain number
- `ZSH_HIGHLIGHT_DIRS_BLACKLIST`

Plugins that call the original's function `_zsh_highlight`, such as `zsh-history-substring-search`, work too.

Differences from `zsh-syntax-highlighting` 0.8.0:

- Only its default highlighter, `main`, exists. `ZSH_HIGHLIGHT_HIGHLIGHTERS` is ignored: `brackets`, `pattern`, `regexp`, `cursor`, `root` and `line` are not ported.
- The default colours are not written to `ZSH_HIGHLIGHT_STYLES`, so the array holds only your own settings. To turn a style off, set it to `none` instead of removing it.
- Your `zsh_directory_name` function is never called: `~[name]` is not looked up while you type.
- Text that would keep zsh's own parser busy for minutes or crash it, such as thousands of nested brackets, gets no colours. Nor does a line that grows without end, such as aliases that each stand for two others. The original can hang or crash on such text, but still colours some of it.
- In a very long buffer, only the 100 rows above the cursor and below it (or a screen, if that is more) have entries in `region_highlight`.
- A buffer of more than about 45 KB gets no colours if it has a `$(...)` or the like: zsh's parser could overflow its stack on such a text. The original takes many seconds there.
- A few rare mistakes of the original are not copied; [docs/architecture.md](docs/architecture.md#syntax-highlighting) lists them.

## How it works

```
key -> ZLE -> zsh/glue.zsh (hooks, widgets) -> build/blood_zsh.so: C shim -> Blood core
                                                    |                          |
                                        zsh's buffer, history,       what to suggest and
                                        tables and display           what to colour
```

The module reads what you type and your history, and writes only what you see. It never runs anything on the line, starts no processes and has no network code. [docs/architecture.md](docs/architecture.md) has the details.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) says how to build, test and send changes. Please report security problems privately, as [SECURITY.md](SECURITY.md) describes.

## Licence

[MIT](LICENSE). The parts that come from the original plugins and from Blood, and the typeface in the graphs, keep their own licences: [NOTICE](NOTICE).

This is an independent project. It is not affiliated with or endorsed by the authors of zsh, the original plugins or Blood.
