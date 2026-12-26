# compat/

Quarantine for Blood v0.0.23 compiler workarounds.

Rules:
- Every workaround lives here, not inline in `blood/core/`.
- Every workaround has a minimal, executable repro test (`*repro*`) that documents the compiler bug. `scripts/check.sh` runs it.
- Note the Blood version and, if known, the upstream issue, so the workaround can be deleted after an upgrade.

Currently empty: nothing up to M3 needed a workaround.
