# Architecture

## Overview

`blood_zsh.so` is a zsh loadable module. zsh resolves zsh API symbols from the running shell, so the module is linked as a bundle with undefined symbols allowed. Blood cannot emit that bundle directly on macOS, so Blood is built as a static library and linked by clang together with a thin C shim.

## Build path (Blood v0.0.23, macOS arm64)

`blood build` rejects macOS `-undefined dynamic_lookup`, so do **not** use `--emit cdylib` directly.

```sh
blood build blood --emit staticlib --emit-header include/blood_zsh.h --rt-prefix blood_zsh_ -o build/libblood_zsh.a
clang -bundle -undefined dynamic_lookup -arch arm64 -Iinclude -I"$ZSH_HEADERS" \
  shim/zsh_shim.c build/libblood_zsh.a -o build/blood_zsh.so
```

`--rt-prefix blood_zsh_` renames runtime symbols (`blood_zsh_thread_enter`, `blood_zsh_thread_leave`, `blood_zsh_last_trap_code`, ...) so they cannot collide with another Blood library loaded into the same process.

## zsh module contract

zsh calls these exported symbols (names end in `_`):

| Symbol | Role |
| --- | --- |
| `setup_(Module)` | Called when the module is loaded. Register nothing heavy. |
| `features_(Module, char ***features)` | Report the builtins/parameters the module provides. |
| `enables_(Module, char ***features, int enabled)` | Enable/disable requested features; register builtins here. |
| `boot_(Module)` | Called after features are enabled. Install hooks if needed. |
| `cleanup_(Module)` | Called before unload. Remove every widget, hook, and highlight added. |
| `finish_(Module)` | Final teardown; release module-owned memory. |

`cleanup_`/`finish_` must undo exactly what `setup_`/`boot_`/`enables_` did, so `zmodload -u` + `zmodload` is idempotent.

## Boundary: thin C shim vs pure Blood core

- **C shim (`shim/`)**: module entry points, reading `BUFFER`/`CURSOR`, calling the Blood exports behind the two builtins, writing `POSTDISPLAY` and `region_highlight`, copying bytes between zsh heaps and Blood buffers. No suggestion or highlighting logic.
- **Blood FFI layer**: `@export` functions only. Translates C buffers to Blood values and back, and converts failures into status codes.
- **Pure Blood core (`blood/core/`)**: suggestion search and highlighting. No zsh, FFI, or filesystem imports. Tested with `blood test` alone.

### Fast builtins instead of ZLE internals

Rather than depending on brittle `zle.mdh` struct offsets, the module exposes two fast builtins, called from a ~20-line ZLE widget wrapper:

- `blood_highlight`: computes highlight regions and writes them with `setaparam("region_highlight", ...)`.
- `blood_suggest`: computes the suggestion and writes it with `setsparam("POSTDISPLAY", ...)` (and `REPLY` where useful).

This keeps 99% of CPU work in Blood with zero forks, while touching only stable zsh parameter APIs.

## Blood v0.0.23 FFI rules

- Declare `ffi: Ffi { symbols: [...] }` in `package.blood`.
- Nullable C arguments must be `Option<std.ffi.CStr>` / `Option<std.ffi.Ptr<T>>`; a raw NULL passed to a non-Option parameter traps on entry.
- Native library entries return zero on trap. Check `blood_zsh_last_trap_code()` on the same thread immediately after every call; nonzero means treat the call as a no-op.
- `@export` cannot return slices. Write into a caller-provided `mut [u8]` plus a `mut u32` length.
- A buffer can be freed after its last use even if C still holds its address; use `defer keep(v)` around FFI calls that hand buffers to C.
- Bracket calls from the shim with `blood_zsh_thread_enter` / `blood_zsh_thread_leave` as declared in the generated header.

## Memory and allocator ownership

| Buffer | Allocated by | Freed by | Notes |
| --- | --- | --- | --- |
| Input buffer bytes passed to Blood | zsh / shim | zsh / shim | Borrowed by Blood only for the duration of the call. |
| Output scratch (`mut [u8]` + len) | shim | shim | Blood writes into it; never retains the pointer. |
| `POSTDISPLAY` / `region_highlight` values | shim, via `zhalloc`/`zalloc` | zsh | Shim copies from scratch into zsh heap memory. |

No pointer crosses the boundary with ambiguous ownership. No Blood panic or abort may unwind into zsh.

## macOS arm64 zsh ABI

- Target exactly one zsh binary: `/bin/zsh` 5.9 (`zsh-5.9-0-g73d3173`), pinned in `toolchain/versions.env`. Homebrew zsh is not installed on the dev Mac mini.
- zsh module headers are not installed on macOS. Fetch the matching source tarball (`ZSH_SOURCE_URL`), build it in a cached directory under `build/` to generate `config.h` and `Src/zsh.mdh`, and compile the shim against those headers.
- At load time and in tests, assert that the running `ZSH_VERSION` equals the pinned `ZSH_VERSION`; refuse to load on mismatch rather than risk ABI drift.
- Module search path of the system zsh: `/usr/lib/zsh/5.9`. Load the built module by explicit path or by adding `build/` to `module_path`.

## PTY test harness

- Spawn `zsh -f -i` under a PTY (`expect` or Python `pty`), with `ZDOTDIR` pointing at a temporary directory containing a minimal `.zshrc` that loads the module, plus a synthetic history file.
- Send keystrokes, read the rendered screen, and assert on `POSTDISPLAY` / `region_highlight` effects.
- Never touch `~/.zshrc` or `~/.zsh_history`.
- Required cases: M2 buffer read/write round trip and unload/reload idempotence; edge inputs (empty, huge, NUL, non-UTF-8); passive-only security (`$(touch MARKER)` in the buffer must not create `MARKER`, and history is unchanged).

## Benchmarks

`scripts/bench.sh` measures per-keystroke latency with `$EPOCHREALTIME`, reporting p50/p95/p99 on a shared fixed corpus of 30-50 synthetic commands, comparing this module against the pure-zsh plugins.

## Compiler workarounds

Any Blood v0.0.23 compiler workaround lives in `compat/` with a minimal repro test, so it can be removed when a newer Blood fixes it.
