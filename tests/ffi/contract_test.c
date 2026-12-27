/*
 * Checks the promises the shim relies on, against the real libblood_zsh.a and without zsh: a trap
 * comes back as status 0 plus a trap code, and the next call works again.
 */
#include "blood_zsh.h"

#include <stdio.h>
#include <string.h>

/* Calls an export on `in`. blood_zsh_suggest searches a fixed page of history, and blood_zsh_highlight
 * knows what learn_facts has found out. */
typedef int32_t (*call)(const uint8_t *in, size_t len, uint8_t *out, size_t cap, uint32_t *written);

static const uint8_t history[] = "ls\0a tail\0a longer tail";

static int32_t
suggest(const uint8_t *in, size_t len, uint8_t *out, size_t cap, uint32_t *written)
{
    uint64_t at = 0;

    return blood_zsh_suggest(in, len, history, sizeof history, &at, out, cap, written);
}

static uint8_t facts[4096];
static size_t facts_len;

static int32_t
highlight(const uint8_t *in, size_t len, uint8_t *out, size_t cap, uint32_t *written)
{
    return blood_zsh_highlight(in, len, 0, facts, facts_len, out, cap, written);
}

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
check_export(const char *name, call export, const char *expected, int32_t empty_status)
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
    check(status == empty_status && !written && !blood_zsh_last_trap_code(), name,
          "recovers, and accepts an empty buffer");
    status = export(in, 1, out, 3, &written);
    check(status == 2 && written == strlen(expected) && !blood_zsh_last_trap_code(), name,
          "says how large an output buffer it needs");
}

/* The command `a` is one word. Every other question about it gets an empty answer. */
static void
learn_facts(void)
{
    const char *name = "blood_zsh_highlight";
    uint8_t out[1024];
    uint32_t written = 0, len;
    size_t at, size;
    int rounds = 0;

    while (highlight((const uint8_t *)"a", 1, out, sizeof out, &written) == 4 && rounds++ < 10)
        for (at = 0; at < written; at += size) {
            memcpy(&len, out + at + 1, sizeof len);
            size = 1 + sizeof len + len;
            check(size <= written - at && facts_len + size + 9 <= sizeof facts, name, "asks whole questions");
            memcpy(facts + facts_len, out + at, size);
            facts_len += size;
            memcpy(facts + facts_len, "\5\0\0\0\1\0\0\0a", 9);
            if (out[at] != 'w')
                memset(facts + facts_len, 0, 4);
            facts_len += out[at] == 'w' ? 9 : 4;
        }
    check(rounds > 0 && rounds < 10, name, "asks for facts until it has them");
    facts[facts_len] = 't';
    facts_len++;
    check(highlight((const uint8_t *)"a", 1, out, sizeof out, &written) == 5 && !written, name,
          "refuses facts that end too early");
    facts_len--;
}

static void
check_pages(void)
{
    const char *name = "blood_zsh_suggest";
    const uint8_t *in = (const uint8_t *)"a";
    uint8_t out[16];
    uint64_t at = 0;
    uint32_t written = 9;
    int32_t status;

    status = blood_zsh_suggest(in, 1, history, 3, &at, out, sizeof out, &written);
    check(status == 3 && !written, name, "reports a page without a match");
    at = 0;
    blood_zsh_suggest(in, 1, history, sizeof history, &at, out, sizeof out, &written);
    status = blood_zsh_suggest(in, 1, history, sizeof history, &at, out, sizeof out, &written);
    check(status == 1 && written == 12 && !memcmp(out, " longer tail", 12), name, "goes on to the next match");
    /* The shim hands over an empty page when there is no history. */
    at = 0;
    status = blood_zsh_suggest(in, 1, out, 0, &at, out + 1, 0, &written);
    check(status == 3 && !blood_zsh_last_trap_code(), name, "accepts an empty page");
    at = UINT64_MAX;
    status = blood_zsh_suggest(in, 1, history, sizeof history, &at, out, sizeof out, &written);
    check(status == 3 && !blood_zsh_last_trap_code(), name, "finds nothing past the end");
}

int
main(void)
{
    check(!blood_zsh_thread_enter(), "blood_zsh_thread_enter", "succeeds");
    check_export("blood_zsh_suggest", suggest, " tail", 3);
    learn_facts();
    check_export("blood_zsh_highlight", highlight, "0 1 fg=red,bold\n", 1);
    check_pages();
    blood_zsh_thread_leave();
    if (!failures)
        puts("ffi contract: OK");
    return failures != 0;
}
