# Security

This module runs inside your shell and sees everything you type. It must never run anything on the command line, change the history, or use the network. Only the build scripts download files, and they check each against a checksum in `toolchain/versions.env`.

Please [report privately](https://github.com/snirsh/blood-zsh/security/advisories/new) if you find

- text that runs, or leaves any trace outside the shell, when it is typed, pasted or suggested,
- text on the command line or in the history that crashes the shell or damages its memory.

Do not open a public issue for these. Include the text and the output of `echo $ZSH_PATCHLEVEL; sw_vers`.

Fixes go to `main`; older commits get none.
