# blood-zsh

Port of [`zsh-autosuggestions`](https://github.com/zsh-users/zsh-autosuggestions) and [`zsh-syntax-highlighting`](https://github.com/zsh-users/zsh-syntax-highlighting) to [Blood](https://github.com/anomalyco/blood), shipped as a zsh loadable module.

## Vision

Fish-style autosuggestions and live syntax highlighting for zsh, computed in Blood and called in-process from ZLE on every keystroke, with no forks and no shell-script overhead. The goal is behaviour parity with the pure-zsh plugins at lower per-keystroke latency.

## Architecture

```
ZLE keystroke -> zsh widget wrapper (~20 lines) -> blood_zsh.so (thin C shim) -> Blood staticlib (pure core)
                                                        |                          |
                                              zsh API: BUFFER, POSTDISPLAY,   suggestion + highlight
                                              region_highlight                computation only
```

Details: [docs/architecture.md](docs/architecture.md). Agent rules: [AGENTS.md](AGENTS.md).

## Quickstart

```sh
# Blood 0.0.23 (macOS arm64) on PATH, e.g. ~/.local/bin/blood
scripts/check.sh
scripts/test.sh
scripts/bench.sh
```

To try the module in a throwaway shell, build it and source the glue:

```sh
scripts/build.sh
zsh -f                      # then, inside it:
source zsh/blood-zsh.zsh    # type something; `blood-zsh-unload` stops it
```

M2 only proves the plumbing: it shows a ` [blood LEN:HASH]` marker after the buffer and underlines the first word. Don't load it together with `zsh-autosuggestions`: both use `POSTDISPLAY`, so that plugin's accept keys would insert the marker into your command line.

Pinned versions live in [`toolchain/versions.env`](toolchain/versions.env).

## Milestone status

| Milestone | Status |
| --- | --- |
| M1 Scaffold: agent-first repo, pins, scripts, CI skeleton | done |
| M2 Minimal `zmodload` module reading/writing the ZLE buffer | done |
| M3 Autosuggestions + PTY tests | planned |
| M4 Syntax highlighting + PTY tests + benchmarks vs pure zsh | planned |
