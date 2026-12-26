/*
 * A stand-in for libblood_zsh.a, linked with the real shim to prove that the shim discards the
 * output of a failed call. The first word of the buffer picks the outcome: `fine` succeeds, `trap`
 * traps, `refuse` returns a failure status, and `long` claims to have written more than fits. With
 * BLOOD_FAULT=enter in the environment, blood_zsh_thread_enter fails. Every call outside an
 * enter/leave pair reports success with garbage, so that a missing bracket shows.
 */
#include "blood_zsh.h"

#include <stdlib.h>
#include <string.h>

enum { OK = 1, REFUSED = 2 };

static int depth;
static int32_t trap_code;

static int32_t
answer(const char *text, uint8_t *out, uint32_t *written)
{
    *written = (uint32_t)strlen(text);
    memcpy(out, text, *written);
    return OK;
}

static int32_t
respond(const char *fine, const uint8_t *buffer, size_t len, uint8_t *out, uint32_t *written)
{
    int32_t status = answer("GARBAGE\n", out, written);

    trap_code = 0;
    if (depth != 1)
        return status;
    if (len >= 4 && !memcmp(buffer, "fine", 4))
        return answer(fine, out, written);
    if (len >= 4 && !memcmp(buffer, "trap", 4))
        trap_code = 4;
    else if (len >= 4 && !memcmp(buffer, "long", 4))
        *written = 1u << 20;
    else
        status = REFUSED;
    return status;
}

int32_t
blood_zsh_suggest(const uint8_t *buffer, size_t len, const uint8_t *history, size_t history_len,
                  uint64_t *at, uint8_t *out, size_t cap, uint32_t *written)
{
    (void)history, (void)history_len, (void)at, (void)cap;
    return respond(" fine", buffer, len, out, written);
}

int32_t
blood_zsh_highlight(const uint8_t *buffer, size_t len, uint8_t *out, size_t cap, uint32_t *written)
{
    (void)cap;
    return respond("0 4 underline\n", buffer, len, out, written);
}

int32_t
blood_zsh_thread_enter(void)
{
    const char *fault = getenv("BLOOD_FAULT");

    if (fault && !strcmp(fault, "enter"))
        return 1;
    depth++;
    return 0;
}

void
blood_zsh_thread_leave(void)
{
    depth--;
}

int32_t
blood_zsh_last_trap_code(void)
{
    return trap_code;
}
