/*
 * A stand-in for libblood_zsh.a whose exports misbehave, linked with the real shim to prove that
 * the shim discards the output of a failed call. A buffer that starts with "trap" makes the call
 * trap; any other buffer makes it refuse.
 */
#include "blood_zsh.h"

#include <string.h>

static int32_t trap_code;

static int32_t
fail(const uint8_t *buffer, size_t len, uint8_t *out, uint32_t *written)
{
    int trapped = len >= 4 && !memcmp(buffer, "trap", 4);

    memcpy(out, "GARBAGE\n", 8);
    *written = 8;
    trap_code = trapped ? 4 : 0;
    return trapped ? 1 : 2;
}

int32_t
blood_zsh_suggest(const uint8_t *buffer, size_t len, uint8_t *out, size_t cap, uint32_t *written)
{
    (void)cap;
    return fail(buffer, len, out, written);
}

int32_t
blood_zsh_highlight(const uint8_t *buffer, size_t len, uint8_t *out, size_t cap, uint32_t *written)
{
    (void)cap;
    return fail(buffer, len, out, written);
}

int32_t
blood_zsh_thread_enter(void)
{
    return 0;
}

void
blood_zsh_thread_leave(void)
{
}

int32_t
blood_zsh_last_trap_code(void)
{
    return trap_code;
}
