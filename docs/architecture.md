# Architecture

## Overview

`blood_zsh.so` is a zsh loadable module. zsh resolves zsh API symbols from the running shell, so the module is linked as a bundle with undefined symbols allowed. Blood cannot emit that bundle directly on macOS, so Blood is built as a static library and linked by clang together with a thin C shim.

## Build path (Blood v0.0.23, macOS arm64)

`blood build` rejects macOS `-undefined dynamic_lookup`, so do **not** use `--emit cdylib` directly. `scripts/build.sh` runs:

```sh
blood build blood --emit staticlib --emit-header include/blood_zsh.h --rt-prefix blood_zsh -o build/libblood_zsh.a
clang -bundle -undefined dynamic_lookup -arch arm64 -DHAVE_CONFIG_H -DMODULE \
  -Iinclude -I"$ZSH_HEADERS" -I"$ZSH_HEADERS/Src" \
  shim/zsh_shim.c build/libblood_zsh.a -o build/blood_zsh.so
```

- `--rt-prefix blood_zsh` renames runtime symbols (`blood_zsh_thread_enter`, `blood_zsh_thread_leave`, `blood_zsh_last_trap_code`, ...) so they cannot collide with another Blood library loaded into the same process. Blood adds the `_` itself and refuses a prefix that ends in one.
- `-undefined dynamic_lookup` accepts any missing symbol, so the build looks up every undefined symbol in the pinned zsh. It also checks that the bundle exports only the six module entry points. A module that fails either check never replaces the previous build.
- `workspace.blood` sits at the repository root because Blood searches for it from the current directory upward.

## zsh module contract

zsh calls these exported symbols (names end in `_`):

| Symbol | Role |
| --- | --- |
| `setup_(Module)` | Called when the module is loaded. Register nothing heavy. |
| `features_(Module, char ***features)` | Report the builtins/parameters the module provides. |
| `enables_(Module, int **enables)` | Enable/disable requested features; register builtins here. |
| `boot_(Module)` | Called after features are enabled. Install hooks if needed. |
| `cleanup_(Module)` | Called before unload. Remove every widget, hook, and highlight added. |
| `finish_(Module)` | Final teardown; release module-owned memory. |

`cleanup_`/`finish_` must undo exactly what `setup_`/`boot_`/`enables_` did, so `zmodload -u` + `zmodload` is idempotent.

The module itself registers only its two builtins. Hooks and widgets belong to `zsh/blood-zsh.zsh`, and `blood-zsh-unload` removes them. After `zmodload -u`, dyld keeps the image mapped: the Blood runtime's exit and fork handlers therefore stay valid, but a rebuilt `blood_zsh.so` needs a new shell. Static data survives too, so `finish_` resets it.

## Boundary: thin C shim vs pure Blood core

- **C shim (`shim/`)**: module entry points, reading `BUFFER`, calling the Blood exports behind the two builtins, writing `POSTDISPLAY` and `region_highlight`, copying bytes between zsh heaps and Blood buffers. No suggestion or highlighting logic.
- **Blood FFI layer**: `@export` functions only. Translates C buffers to Blood values and back, and converts failures into status codes.
- **Pure Blood core (`blood/core/`)**: suggestion search and highlighting. No zsh, FFI, or filesystem imports. Tested with `blood test` alone. It is its own package, but `blood check` still accepts `extern service` and `needs { std.sys.Fs }` there, so `scripts/check.sh` enforces the boundary with an allowlist of `std` modules.

### Fast builtins instead of ZLE internals

Rather than depending on brittle `zle.mdh` struct offsets, the module exposes two fast builtins, called from a ~20-line ZLE widget wrapper:

- `blood_highlight`: computes highlight regions and writes them with `setaparam("region_highlight", ...)`. Its entries carry `memo=blood-zsh`, so each call replaces its own and keeps other plugins'.
- `blood_suggest`: computes the suggestion and writes it with `setsparam("POSTDISPLAY", ...)`. It replaces only text it wrote itself, because widgets such as `narrow-to-region` show part of the user's line there.

There are no forks, and no ZLE internals: the shim uses zsh's parameter functions plus the flags in `Param`, which tell ZLE's own parameters from a user's variables with the same names.

Both builtins queue signals while they run. zsh runs builtins with signals unqueued, so a user's trap could otherwise fire inside an allocation and corrupt the heap.

| Exit status | Meaning |
| --- | --- |
| 0 | The display state was updated. |
| 1 | Blood trapped or refused; this module's display state was cleared. |
| 2 | Not in a widget, or ZLE's parameters are read-only (completion widgets); nothing was touched. |

### M2 placeholders

Until M3 and M4 replace them, `suggest` shows ` [blood LEN:FNV1A]`, which depends on every byte of the buffer, and `highlight` underlines the first word. Region offsets count UTF-8 characters, so in a single-byte locale (`LC_ALL=C`) a first word with valid multibyte characters is underlined short; M4 must handle both.

## Blood v0.0.23 FFI rules

- Declare `ffi: Ffi { symbols: [...] }` in `package.blood`. It must list the package's own `@export` names too.
- Nullable C arguments must be `Option<std.ffi.CStr>` / `Option<std.ffi.Ptr<T>>`; a raw NULL passed to a non-Option parameter traps on entry. A `[T]` accepts `(NULL, 0)`. No current export takes a nullable argument.
- Native library entries return zero on trap. Check `blood_zsh_last_trap_code()` on the same thread immediately after every call; nonzero means treat the call as a no-op. Success is status 1, so a trap can never look like success.
- `@export` cannot return slices. Write into a caller-provided `mut [u8]` plus a `mut u32` length.
- A buffer can be freed after its last use even if C still holds its address; use `defer keep(v)` around FFI calls that hand buffers to C. No current export calls into C.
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
- `/bin/zsh` has `x86_64` and `arm64e` slices but no `arm64` one, and Blood emits only `arm64`. Verified on macOS 27.2: the `arm64e` process loads the `arm64` bundle and calls its builtins. The shim calls zsh's exported functions directly and never through function pointers stored in zsh's structs, which an `arm64e` zsh may sign.
- zsh module headers are not installed on macOS. `scripts/zsh-headers.sh` fetches the matching source tarball (`ZSH_SOURCE_URL`, checked against `ZSH_SOURCE_SHA256`), generates `config.h` and `Src/zsh.mdh`, and caches them under `.cache/`.
- That tarball is zsh's official release, not GitHub's tag archive. The archive has no `configure` script and would need autoconf; the `Src/` trees are otherwise identical.
- `setup_` refuses to load unless the running `ZSH_VERSION` equals the pinned one, rather than risk ABI drift.
- Module search path of the system zsh: `/usr/lib/zsh/5.9`. `zmodload` accepts only names relative to `module_path`, not file paths, so `zsh/blood-zsh.zsh` appends `build/` to it.

## PTY test harness

`tests/pty/zle_test.py` (Python standard library only) runs every case in its own shell, in parallel:

- Spawn `zsh -f -i` under a PTY, with `HOME` and `ZDOTDIR` pointing at a temporary directory that holds a synthetic history file and a setup script. `-f` skips `.zshrc`, so the test sources the setup script.
- Send keystrokes, read the rendered screen, and assert on `POSTDISPLAY` / `region_highlight` effects. Expected values are computed independently in Python.
- `build/fault/blood_zsh.so` links the real shim with `tests/fault/trapping_blood.c`, whose exports trap, refuse or misreport their output, to prove that the shim discards it.
- In a UTF-8 locale zsh itself truncates `BUFFER=` at a malformed byte and turns typed ones into `?`, so exact non-UTF-8 bytes are tested under `LC_ALL=C`.
- Never touch `~/.zshrc` or `~/.zsh_history`.
- Required cases: M2 buffer read/write round trip and unload/reload idempotence; edge inputs (empty, huge, NUL, non-UTF-8); passive-only security (`$(touch MARKER)` in the buffer must not create `MARKER`, and history is unchanged).

## Benchmarks

Planned for M4: `scripts/bench.sh` will measure per-keystroke latency with `$EPOCHREALTIME`, reporting p50/p95/p99 on a shared fixed corpus of 30-50 synthetic commands, comparing this module against the pure-zsh plugins.

## Compiler workarounds

Any Blood v0.0.23 compiler workaround lives in `compat/` with a minimal repro test, so it can be removed when a newer Blood fixes it.
