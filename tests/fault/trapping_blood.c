/*
 * A stand-in for libblood_zsh.a, linked with the real shim to prove that the shim discards the
 * output of a failed call. The first word of the buffer picks the outcome: `fine` succeeds, `trap`
 * traps, `refuse` returns a failure status, and `long` claims to have written more than fits. Only for
 * highlights, `more` always wants a larger buffer, `asks` never has enough facts, and `cuts` asks a
 * question that ends too early. With BLOOD_FAULT=enter in the environment, blood_zsh_thread_enter fails.
 * Every call outside an enter/leave pair or with the wrong signals blocked reports success with garbage,
 * so that a mistake there shows.
 */
#include "blood_zsh.h"

#include <signal.h>
#include <stdlib.h>
#include <string.h>

enum { OK = 1, TOO_SMALL = 2, NEED_FACTS = 4, REFUSED = 5 };

static int depth;
static int32_t trap_code;

/* zsh's own: whether traps have to wait. */
extern volatile int queueing_enabled;

/* A trap of the user must wait. A blocked fault would come back without end, so for those zsh has to queue. */
static int
is_guarded(void)
{
    static const int traps[] = {SIGINT, SIGHUP, SIGTERM, SIGCHLD, SIGALRM, SIGWINCH, SIGUSR1};
    static const int faults[] = {SIGSEGV, SIGBUS, SIGILL, SIGFPE, SIGTRAP, SIGABRT};
    sigset_t blocked;
    size_t i;

    sigprocmask(SIG_BLOCK, NULL, &blocked);
    for (i = 0; i < sizeof(traps) / sizeof(*traps); i++)
        if (!sigismember(&blocked, traps[i]))
            return 0;
    for (i = 0; i < sizeof(faults) / sizeof(*faults); i++)
        if (sigismember(&blocked, faults[i]))
            return 0;
    return depth == 1 && queueing_enabled;
}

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
    if (!is_guarded())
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
blood_zsh_highlight(const uint8_t *line, size_t len, uint64_t hidden, const uint8_t *facts, size_t facts_len,
                    uint8_t *out, size_t cap, uint32_t *written)
{
    int32_t status = respond("0 4 underline\n", line, len, out, written);

    (void)hidden, (void)facts, (void)facts_len;
    if (!is_guarded() || len < 4 || status != REFUSED)
        return status;
    if (!memcmp(line, "more", 4)) {
        *written = (uint32_t)cap + 1;
        return TOO_SMALL;
    }
    if (!memcmp(line, "asks", 4)) {
        memcpy(out, "t\1\0\0\0x", *written = 6);
        return NEED_FACTS;
    }
    if (!memcmp(line, "cuts", 4)) {
        memcpy(out, "t\377\377\377\377x", *written = 6);
        return NEED_FACTS;
    }
    return status;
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
