# Contributing

Bug reports and pull requests are welcome. For a larger change, open an issue first, so that we can agree on it before you write the code.

## Set up

You need what the [README](README.md#install) lists for the installation, and `shellcheck` (`brew install shellcheck`). `python3` comes with Apple's command line tools. The scripts download the pinned Blood compiler, zsh's headers and the original plugins into `.cache/` when they first need them.

```sh
scripts/check.sh         # linters, unit tests, build
scripts/test.sh          # the tests in a real zsh
scripts/conformance.sh   # the same colours as the original highlighter?
```

A pull request needs all three to pass; CI runs them too. Name tests from `tests/pty/zle_test.py` to run only those: `scripts/test.sh test_settings test_accepts_in_vi_mode`.

To try a change by hand, start a new shell after each build. A running one keeps the module that it has loaded.

The tests start `zsh -f` with a temporary home. They never touch your own `~/.zshrc` or history, and new tests must not either.

## Where things go

[docs/architecture.md](docs/architecture.md) explains how the parts work together. [AGENTS.md](AGENTS.md) has the layout and the rules that every change keeps, whoever or whatever writes it. The most important ones:

- What to suggest and what to colour is decided in `blood/core/`, which is pure Blood. The C in `shim/` only talks to zsh.
- Nothing on the command line may ever run because of this module, and no text on it may crash the shell.
- The original plugins define the right behaviour. Where this one differs on purpose, the README or the architecture document says so. For highlighting, `scripts/conformance.sh` also has to know: add an exception to `comparable` or `difference` in `tests/conformance/fuzz.py`, or an adapted case to `tests/conformance/adapted/`.
- A fix comes with a test that fails without it.

If a change could affect speed, run `scripts/bench.sh` before and after it, with other programs closed, and put both results into the pull request. You do not need to update the README's graphs.

## Licence

Your contribution is under this project's [MIT licence](LICENSE). If you take code from elsewhere, say so in the pull request, and add its licence to [NOTICE](NOTICE).
