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

Pinned versions live in [`toolchain/versions.env`](toolchain/versions.env).

## Milestone status

| Milestone | Status |
| --- | --- |
| M1 Scaffold: agent-first repo, pins, scripts, CI skeleton | done |
| M2 Minimal `zmodload` module reading/writing the ZLE buffer | in progress |
| M3 Autosuggestions + PTY tests | planned |
| M4 Syntax highlighting + PTY tests + benchmarks vs pure zsh | planned |
