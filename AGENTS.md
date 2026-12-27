# AGENTS.md

Agent guide for `blood-zsh`: a port of `zsh-autosuggestions` and `zsh-syntax-highlighting` to Blood (anomalyco/blood) as a zsh loadable module. This is the only agent instruction file; do not add `CLAUDE.md`.

## What this is

Both upstream plugins hook zsh's line editor (ZLE) in-process on every keystroke. An external CLI cannot do that, so this project ships a zsh module (`blood_zsh.so`) loaded with `zmodload`: a razor-thin C shim that speaks zsh's module ABI, linked against a Blood static library that does the real work.

## Layout

- `shim/`: C shim. `zsh_shim.c`: module entry points, zsh API calls, memory copies. `facts.c`: answers the highlighter's questions from zsh's tables. No logic.
- `blood/`: Blood package. A small FFI boundary layer plus the pure core.
- `workspace.blood`: the Blood workspace (`blood`, `blood/core`).
- `blood/core/`: pure Blood core. Zero zsh, FFI, or filesystem imports. Unit-testable with `blood test` without `zmodload`.
- `zsh/`: the ZLE glue. `blood-zsh.zsh` is the file to source; it loads `glue.zsh` safe from the user's aliases and options. `glue.zsh`: the redraw hook that calls the module's builtins, the wrappers around accept widgets, and the `autosuggest-*` widgets. Only what needs zsh itself; what to suggest or highlight is decided in `blood/core/`.
- `include/`: generated `blood_zsh.h` (build output, gitignored).
- `compat/`: quarantined workarounds for bugs of the pinned Blood compiler, each with a minimal repro test.
- `tests/`: FFI contract, fault injection, PTY integration, security and edge tests, and `conformance/`, which compares the highlighter with the original. Blood unit tests sit next to the code in `blood/`.
- `bench/`: benchmark harness, fixtures, the published `results.json`, and `charts/`, which draws the README's graphs from it into `docs/assets/`, and the picture at its top from a real shell (`demo.py`).
- `scripts/`: `check.sh`, `test.sh`, `conformance.sh`, `bench.sh`, plus `build.sh` (builds `build/blood_zsh.so`), `blood.sh` (downloads and caches the Blood compiler), `zsh-headers.sh` (generates and caches zsh's headers) and `original-plugins.sh` (downloads and caches the original plugins). `toolchain/versions.env`: pinned versions.

## Invariants (judgment calls live here; enforceable rules live in scripts/check.sh)

1. **Boundary.** Keep the C shim razor-thin: `setup_`, `features_`, `enables_`, `boot_`, `cleanup_`, `finish_`, buffer marshalling, `region_highlight`. Everything else belongs in the pure Blood core. If you are tempted to put a decision in C, put it in Blood.
2. **Build path.** Use `--emit staticlib` plus the C shim, not `--emit cdylib` directly: `blood build` rejects macOS `-undefined dynamic_lookup`. See `docs/architecture.md`.
3. **Never panic or abort across the C ABI.** Fail safe to a no-op with an explicit status code. After every Blood call, the shim checks the trap code on the same thread and degrades to "no suggestion / no highlight".
4. **Reload safety.** `zmodload -u` followed by `zmodload` again must be idempotent: no leaked hooks, widgets, or highlights, no double registration.
5. **Memory ownership is explicit.** Document who allocates and who frees every buffer crossing C and Blood. Blood never returns slices from `@export`; it writes into caller-provided buffers. The shim copies results into zsh's `zhalloc`/`zalloc` heap.
6. **Passive only.** The module reads the buffer and history and writes display state. It must never execute buffer contents, run command substitutions, or mutate history. `$(touch ...)` typed in the buffer must never create the file.
7. **Edge inputs.** Empty buffer, very large buffer, embedded NUL, and non-UTF-8 bytes must not crash or corrupt the display.
8. **Hermetic tests.** Integration tests run `zsh -f` with a temporary `ZDOTDIR` and synthetic history. Never read or write `~/.zshrc` or `~/.zsh_history`.
9. **One pin.** `toolchain/versions.env` is the single source of truth for the Blood version, the target zsh version and the original plugins. Do not hardcode versions elsewhere.
10. **Workarounds stay quarantined.** Any workaround for a bug of the pinned Blood compiler goes in `compat/` with a minimal repro test, never inline in core logic.

## Commands

```sh
scripts/check.sh   # tools present, pins match, C shim -Wall -Wextra -Werror, shellcheck, Blood check/lint/test, builds
scripts/test.sh    # unit tests + PTY integration + security + edge tests
scripts/conformance.sh [cases|fuzz]   # the same regions as the original, on its own test cases and on fixed and random lines of ours
scripts/bench.sh   # p50/p95/p99 keystroke latency vs pure-zsh plugins on fixed synthetic fixtures
```

## Commits

- In the maintainer's own checkout, commit with: `git -c core.hooksPath=/dev/null -c user.name='Snir Sharristh' -c user.email='19727433+snirsh@users.noreply.github.com' commit --no-gpg-sign -m "..."`. Everybody else commits under their own name.
- No `Co-authored-by` or AI trailers. Verify with `git log --format=%B`.
- Only the maintainer changes the repository's visibility or settings.

## Roadmap

- **M1 Scaffold** (done): agent-first repo, pins, scripts, CI skeleton, docs.
- **M2 Minimal module** (done): Blood staticlib + C shim loads in zsh via `zmodload`, reads and writes the live ZLE buffer; PTY test proves it; `zmodload -u` + reload is idempotent.
- **M3 Autosuggestions** (done): history-prefix suggestions rendered via `POSTDISPLAY`, accepted whole or in part, PTY-tested, passive-only security test.
- **M4 Syntax highlighting** (done): highlighting via `region_highlight`, PTY-tested, benchmarks vs pure-zsh plugins, shown in the README with graphs in the Blood language's visual style.
