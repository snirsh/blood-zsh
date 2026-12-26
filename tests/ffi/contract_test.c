/*
 * Checks the promises the shim relies on, against the real libblood_zsh.a and without zsh: a trap
 * comes back as status 0 plus a trap code, and the next call works again.
 */
#include "blood_zsh.h"

#include <stdio.h>
#include <string.h>

typedef int32_t (*blood_export)(const uint8_t *, size_t, uint8_t *, size_t, uint32_t *);

static int failures;

static void
check(int ok, const char *export, const char *what)
{
    if (!ok) {
        fprintf(stderr, "FAIL: %s: %s (trap %d)\n", export, what, blood_zsh_last_trap_code());
        failures++;
    }
}

static void
check_export(const char *name, blood_export export, const char *expected)
{
    const uint8_t *in = (const uint8_t *)"a";
    uint8_t out[64];
    uint32_t written = 0;
    int32_t status;

    status = export(in, 1, out, sizeof out, &written);
    check(status == 1 && !blood_zsh_last_trap_code(), name, "succeeds with status 1");
    check(written == strlen(expected) && !memcmp(out, expected, written), name, "writes its result");

    status = export(NULL, 5, out, sizeof out, &written);
    check(!status && blood_zsh_last_trap_code(), name, "traps on a NULL buffer with a length");
    status = export(in, 1, out, sizeof out, NULL);
    check(!status && blood_zsh_last_trap_code(), name, "traps on a NULL length pointer");
    status = export(out, 1, out, sizeof out, &written);
    check(!status && blood_zsh_last_trap_code(), name, "traps on overlapping buffers");

    status = export(NULL, 0, out, sizeof out, &written);
    check(status == 1 && !written && !blood_zsh_last_trap_code(), name, "recovers, and accepts an empty buffer");
    status = export(in, 1, out, 3, &written);
    check(status == 2 && !written && !blood_zsh_last_trap_code(), name, "refuses a short output buffer");
}

int
main(void)
{
    check(!blood_zsh_thread_enter(), "blood_zsh_thread_enter", "succeeds");
    check_export("blood_zsh_suggest", blood_zsh_suggest, " [blood 1:e40c292c]");
    check_export("blood_zsh_highlight", blood_zsh_highlight, "0 1 underline\n");
    blood_zsh_thread_leave();
    if (!failures)
        puts("ffi contract: OK");
    return failures != 0;
}
