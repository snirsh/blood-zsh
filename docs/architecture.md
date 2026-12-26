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

The module itself registers only its two builtins. Hooks, widgets and the text in `POSTDISPLAY` belong to `zsh/blood-zsh.zsh`, and `blood-zsh-unload` removes them. After `zmodload -u`, dyld keeps the image mapped: the Blood runtime's exit and fork handlers therefore stay valid, but a rebuilt `blood_zsh.so` needs a new shell. Static data survives too, so `finish_` resets it.

## Boundary: thin C shim vs pure Blood core

- **C shim (`shim/`)**: module entry points, reading `BUFFER` and the history, calling the Blood exports behind the two builtins, writing `POSTDISPLAY` and `region_highlight`, copying bytes between zsh heaps and Blood buffers. No suggestion or highlighting logic.
- **Blood FFI layer**: `@export` functions only. Translates C buffers to Blood values and back, and converts failures into status codes.
- **Pure Blood core (`blood/core/`)**: suggestion search and highlighting. No zsh, FFI, or filesystem imports. Tested with `blood test` alone. It is its own package, but `blood check` still accepts `extern service` and `needs { std.sys.Fs }` there, so `scripts/check.sh` enforces the boundary with an allowlist of `std` modules.

### Fast builtins instead of ZLE internals

Rather than depending on brittle `zle.mdh` struct offsets, the module exposes two fast builtins for the ZLE glue. Before every redraw it calls `blood_highlight`, and `blood_suggest` if the line no longer follows the suggestion on display:

- `blood_highlight`: computes highlight regions and writes them with `setaparam("region_highlight", ...)`. Its entries carry `memo=blood-zsh`, so each call replaces its own and keeps other plugins'.
- `blood_suggest`: looks `BUFFER` up in the history and replaces `POSTDISPLAY` with the rest of the match, or with nothing. The caller decides whether `POSTDISPLAY` may be replaced. If the glue's array `_blood_zsh_latest` exists, it gets the same text, so the glue can tell it from other plugins' text.

There are no forks, and no ZLE internals: the shim uses zsh's parameter, history and pattern functions, plus the flags in `Param`, which tell ZLE's own parameters from a user's variables with the same names.

Both builtins block signals while they run. zsh would otherwise run a user's trap at once, inside an allocation or while the shim reads the history, which the trap may free. The one exception is the ignore pattern: some patterns take minutes on some entries, and ^C has to stop them. While zsh's matcher runs, signals are only queued, the matcher runs their traps at points where that is safe, and the shim then looks its place in the history up again if a signal arrived.

| Exit status | Meaning |
| --- | --- |
| 0 | The display state was updated. |
| 1 | Blood trapped or refused, or ^C stopped the lookup; this module's display state was cleared. |
| 2 | Not in a widget, or ZLE's parameters are read-only (completion widgets); nothing was touched. |

### Suggestion lookup

`blood/core/suggest.blood` searches history entries, newest first, for the first one that starts with the buffer. An entry equal to the buffer also ends the search and leaves nothing to show, as in `zsh-autosuggestions`.

- The shim copies the history into pages of about 16 KiB, newest first, and asks again with an older page while Blood answers `NO_MATCH`. A match among recent commands costs about 7 µs whatever the history size; finding nothing in 10,000 entries costs about 0.2 ms.
- The walk starts where zsh's own `$history` scan starts, so it sees the same entries in the same order.
- `BUFFER` and the entries stay in zsh's metafied encoding. It escapes NUL, which can therefore end each entry, and one string is a prefix of another exactly when its encoded form is.
- `ZSH_AUTOSUGGEST_HISTORY_IGNORE` needs zsh's own pattern matcher, so the shim applies it, the way zsh applies `HISTORY_IGNORE`. It tests only the entry Blood found. If the user ignores that one, Blood goes on from the offset where it stopped. The matcher recurses for each repetition in a pattern and each group around it, and can overflow the stack: at about 20,000 characters for `?(#c50,)`, at 3,600 for a pattern with five nested alternatives. So entries longer than 1,024 characters count as ignored without asking it. Below that, zsh itself can still crash on very deeply nested patterns, and at any length on some that repeat a group which can match nothing, such as `(a#)(#c1,)z`.

### ZLE glue

`zsh/blood-zsh.zsh` holds what only zsh can do. It keeps the suggestion on display and the buffer it was made for in arrays, with one element for each level of `recursive-edit`: widgets such as `read-from-minibuffer` bring back the outer level's `POSTDISPLAY` when they return. This shell code takes about 60 µs per redraw, more than a typical lookup.

- **Redraw hook** (`zle-line-pre-redraw`). It keeps the suggestion while the user types along it or only moves the cursor, and otherwise calls `blood_suggest`. It shows nothing after a widget in `ZSH_AUTOSUGGEST_CLEAR_WIDGETS` (moving through the history), during an incremental search or a completion menu, on a line that starts out filled, while disabled, or past `ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE`. It then colours the suggestion with an entry marked `memo=blood-zsh-suggestion`.
- **Wrappers.** Accepting has to extend the buffer before the original widget moves the cursor, so the widgets in the three accept lists are wrapped. So are the widgets that can open a completion menu, because the hook also runs while the menu is open and cannot tell; `send-break`, `push-input` and `push-line-or-edit`, because no hook runs when they abandon the line; and the hooks `zle-line-init`, `zle-line-pre-redraw` and `zle-line-finish`, whether or not they exist. `zsh-autosuggestions` wraps every widget instead. Before every prompt the glue wraps again what other plugins have replaced or wrapped. Of nested wrappers around one hook, only the outermost runs the glue's part.
- **Why not `add-zle-hook-widget`.** It makes the hook's present widget the first one that its dispatcher calls. If that widget wraps the dispatcher itself, the two call each other without end, and the glue cannot tell: a plugin may have copied the widget or called its function by name. The dispatcher also stops at the first hook that fails.
- **What may be accepted.** Only a suggestion that the user could see. While more keys wait, in the terminal or in a `bindkey -s` macro, zsh goes on to the next one at once, so the hook looks nothing up until the last of them: a macro that ends in `^E^M` never runs a suggestion. It must also be made for the current buffer. A trap or a `zle -F` handler can change the line without a redraw hook, which leaves the old suggestion on the screen.
- **Who may accept.** A wrapper accepts only when ZLE itself runs it for a key, also inside `recursive-edit` and `vared`; the hooks note how deep in the function stack that is. Called from another widget, or as the motion of a vi operator (`MARK` is then -1), it only moves the cursor. Otherwise a user's widget that calls `end-of-line` and `accept-line` would run the suggestion. `autosuggest-accept` and `autosuggest-execute` are explicit requests, so other widgets may call them.
- **Other plugins' text.** Widgets such as `narrow-to-region` show part of the user's line in `POSTDISPLAY`. Text other than the glue's own is never replaced or accepted.
- **Interrupts.** ^C or a failing trap can end the glue's code between any two commands, so each step leaves a state that the next redraw can work from. zsh 5.9 also has a bug to avoid: if the signal arrives just before it substitutes `$b` in `[[ $a == "$b" ]]`, it caches the text `$b` itself as that condition's pattern, and the condition stays wrong until the shell ends. The glue compares with `_blood-zsh-same` instead, and `scripts/check.sh` rejects such conditions.
- **Execution.** Only `autosuggest-execute` and the widgets in `ZSH_AUTOSUGGEST_EXECUTE_WIDGETS` run a suggestion; without one they run the line as it is. The list is empty, and the widget unbound, until the user changes that.

### M2 placeholder

Until M4 replaces it, `highlight` underlines the first word. Region offsets count UTF-8 characters, so in a single-byte locale (`LC_ALL=C`) a first word with valid multibyte characters is underlined short; M4 must handle both.

## Blood v0.0.23 FFI rules

- Declare `ffi: Ffi { symbols: [...] }` in `package.blood`. It must list the package's own `@export` names too.
- Nullable C arguments must be `Option<std.ffi.CStr>` / `Option<std.ffi.Ptr<T>>`; a raw NULL passed to a non-Option parameter traps on entry. A `[T]` accepts `(NULL, 0)`. No current export takes a nullable argument.
- Statuses are 1 for success, 2 for an output buffer that is too small and 3 for a page of history without a match.
- Native library entries return zero on trap. Check `blood_zsh_last_trap_code()` on the same thread immediately after every call; nonzero means treat the call as a no-op. Success is status 1, so a trap can never look like success.
- `@export` cannot return slices. Write into a caller-provided `mut [u8]` plus a `mut u32` length.
- A buffer can be freed after its last use even if C still holds its address; use `defer keep(v)` around FFI calls that hand buffers to C. No current export calls into C.
- Bracket calls from the shim with `blood_zsh_thread_enter` / `blood_zsh_thread_leave` as declared in the generated header.

## Memory and allocator ownership

| Buffer | Allocated by | Freed by | Notes |
| --- | --- | --- | --- |
| Input buffer bytes passed to Blood | zsh / shim | zsh / shim | Borrowed by Blood only for the duration of the call. |
| History page passed to Blood | shim, via `zhalloc` | zsh, after the widget | A copy, so Blood never sees zsh's own entries. |
| Output scratch (`mut [u8]` + len) | shim, on the stack or via `zhalloc` | shim or zsh | Blood writes into it; never retains the pointer. A suggestion is part of an entry, so a buffer the size of the page always fits. |
| `POSTDISPLAY` / `region_highlight` values | shim, via `zalloc` (`ztrdup`, `bicat`) | zsh | Never `zhalloc`: zsh frees each value when it is replaced. |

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
- Send keystrokes, read the rendered screen, and assert on `POSTDISPLAY` / `region_highlight` effects. Keys sent together count as a burst, in which nothing is suggested: `Shell.type()` waits for the suggestion before it presses an accept key. Expected values are computed independently in Python.
- `build/fault/blood_zsh.so` links the real shim with `tests/fault/trapping_blood.c`, whose exports trap, refuse or misreport their output, to prove that the shim discards it.
- In a UTF-8 locale zsh itself truncates `BUFFER=` at a malformed byte and turns typed ones into `?`, so exact non-UTF-8 bytes are tested under `LC_ALL=C`.
- Never touch `~/.zshrc` or `~/.zsh_history`.
- Required cases: suggesting while typing, accepting, and partial accept in emacs and vi mode; unload/reload idempotence; edge inputs (empty, huge, NUL, non-UTF-8) in the buffer and in the history; passive-only security (`$(touch MARKER)`, typed or suggested, must not create `MARKER`, and history is unchanged).

## Benchmarks

Planned for M4: `scripts/bench.sh` will measure per-keystroke latency with `$EPOCHREALTIME`, reporting p50/p95/p99 on a shared fixed corpus of 30-50 synthetic commands, comparing this module against the pure-zsh plugins.

## Compiler workarounds

Any Blood v0.0.23 compiler workaround lives in `compat/` with a minimal repro test, so it can be removed when a newer Blood fixes it.
