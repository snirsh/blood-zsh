/*
 * zsh module ABI on one side, the Blood exports on the other. This file only
 * marshals bytes; decisions about their content belong in blood/core. The one
 * exception is the user's ignore pattern, which needs zsh's own matcher.
 */
#define IMPORTING_MODULE_zshQsmain 1
#include "zsh.mdh"

#include "blood_zsh.h"
#include "facts.h"

/* Builtin exit statuses. */
enum {
    SHOWN = 0,
    FAILED = 1,        /* Blood trapped or refused, or ^C: the display state was cleared */
    NOT_IN_WIDGET = 2, /* no writable ZLE state here: nothing was touched */
    NOTHING_FOUND = 3  /* no history entry starts with the buffer: the suggestion was cleared */
};

/* The statuses of blood/ffi.blood that the shim acts on. */
enum {
    BLOOD_TRAPPED = 0,
    BLOOD_OK = 1,
    BLOOD_OUTPUT_TOO_SMALL = 2,
    BLOOD_NO_MATCH = 3,
    BLOOD_NEED_FACTS = 4
};

/* Room for the regions or questions of an ordinary line. Blood says how much a longer one needs. */
#define REPLY_SIZE 4096

/* Far more than a line needs: each level of nesting and each alias in a chain takes a few rounds. */
#define MAX_ROUNDS 1000

/* Blood gets the history in pages of about this size, so an early match costs little. */
#define PAGE_SIZE 16384

/*
 * With an ignore pattern, entries of more characters than this count as ignored.
 * zsh's matcher recurses for each repetition in a pattern such as `?(#c50,)`, and
 * for each group around it. It overflows the stack at about 20000 characters for
 * that pattern, and at 3600 for one with five nested alternatives.
 */
#define MATCH_LIMIT 1024

/* Marks the region_highlight entries that belong to this module. */
#define MEMO " memo=blood-zsh"

/* The glue's array, if the glue is loaded, that tells which text in POSTDISPLAY is not another plugin's. */
#define LATEST_TEXT "_blood_zsh_latest"

/*
 * ZLE's parameters are special and exist only while a widget runs, so ordinary
 * parameters that share their names never match. `private` ones are special too,
 * but hidden. This calls gethashnode2 rather than paramtab->getnode because zsh
 * is arm64e: it may sign the function pointers it stores, and arm64 code cannot
 * call a signed pointer.
 */
static int
zle_param(const char *name, int refused_flags)
{
    Param pm = (Param)gethashnode2(paramtab, name);

    return pm && (pm->node.flags & PM_SPECIAL) && !(pm->node.flags & (PM_HIDE | refused_flags));
}

static int
in_widget(void)
{
    return zle_param("BUFFER", 0) && zle_param("POSTDISPLAY", PM_READONLY) &&
           zle_param("region_highlight", PM_READONLY);
}

/* Every string below that zhalloc or dupstring makes lives until the widget ends. */

/* BUFFER in zsh's metafied encoding. A widget may have unset it. */
static char *
read_buffer(void)
{
    char *buffer = getsparam("BUFFER");

    return buffer ? buffer : dupstring("");
}

/*
 * Compiles ZSH_AUTOSUGGEST_HISTORY_IGNORE as zsh itself does HISTORY_IGNORE.
 * NULL if it is unset, empty or malformed.
 */
static Patprog
ignored_entries(void)
{
    char *pattern = getsparam("ZSH_AUTOSUGGEST_HISTORY_IGNORE");

    if (!pattern || !*pattern)
        return NULL;
    tokenize(pattern = dupstring(pattern));
    remnulargs(pattern);
    return patcompile(pattern, 0, NULL);
}

/*
 * Whether the user ignores the entry `line`. Some patterns take minutes, so this
 * lets signals through for ^C to work, but queued: zsh's matcher runs the traps
 * where it is safe. They may free the history, so `*next` is looked up again
 * after a signal; doing so every time would take quadratic time.
 */
static int
is_ignored(Patprog ignored, char *line, Histent *next, const sigset_t *users_mask)
{
    zlong next_number = *next ? (*next)->histnum : 0;
    int handled = queue_front, matches;
    sigset_t blocked;

    if (MB_METASTRLEN(line) > MATCH_LIMIT)
        return 1;
    queue_signals();
    sigprocmask(SIG_SETMASK, users_mask, &blocked);
    matches = pattry(ignored, line);
    sigprocmask(SIG_SETMASK, &blocked, NULL);
    unqueue_signals();
    if (*next && queue_front != handled)
        *next = gethistent(next_number, GETHIST_UPWARD);
    return matches;
}

/*
 * Copies one page of history entries, newest first and each ending in NUL, and
 * moves `*entry` to the first one left out. The entries stay metafied, so none
 * contains a NUL itself.
 */
static char *
read_history(Histent *entry, size_t *len)
{
    size_t size = 0;
    char *page, *end;
    Histent stop;

    for (stop = *entry; stop && size < PAGE_SIZE; stop = up_histent(stop))
        size += strlen(stop->node.nam) + 1;
    page = end = zhalloc(size + 1);
    for (; *entry != stop; *entry = up_histent(*entry))
        end = stpcpy(end, (*entry)->node.nam) + 1;
    *len = size;
    return page;
}

/* Replaces whatever is displayed after the buffer. */
static void
write_postdisplay(const char *text)
{
    char *current = getsparam("POSTDISPLAY");

    if (gethashnode2(paramtab, LATEST_TEXT)) {
        char **latest = zalloc(2 * sizeof(*latest));

        latest[0] = ztrdup(text);
        latest[1] = NULL;
        setaparam(LATEST_TEXT, latest);
    }
    if (*text || (current && *current)) /* zsh 5.9 leaks the old value if both are empty */
        setsparam("POSTDISPLAY", ztrdup(text));
}

/*
 * Replaces this module's region_highlight entries with the newline-terminated
 * `regions` and keeps everyone else's. setaparam takes over the array.
 */
static void
write_highlights(char *regions, int len)
{
    char **old = getaparam("region_highlight"), **entries, **next, *line, *end;
    int count = old ? arrlen(old) : 0;

    for (line = regions; line < regions + len; line++)
        count += *line == '\n';
    entries = next = (char **)zalloc((count + 1) * sizeof(*entries));
    for (; old && *old; old++)
        if (!strsfx(MEMO, *old))
            *next++ = ztrdup(*old);
    for (line = regions; (end = memchr(line, '\n', regions + len - line)); line = end + 1) {
        *end = '\0';
        *next++ = bicat(line, MEMO);
    }
    *next = NULL;
    /* zsh 5.9 frees the old memos only when the number of entries changes. */
    setaparam("region_highlight", (char **)zshcalloc(sizeof(char *)));
    setaparam("region_highlight", entries);
}

/* Blood's status, or BLOOD_TRAPPED if its output cannot be trusted. */
static int32_t
checked(int32_t status, uint32_t written, size_t size)
{
    return blood_zsh_last_trap_code() || (written > size && status != BLOOD_OUTPUT_TOO_SMALL) ? BLOOD_TRAPPED : status;
}

/*
 * Blocks the signals meanwhile. zsh would run a user's trap at once, even in
 * the middle of an allocation, and the trap could free the history being read.
 * Those that report a fault cannot be blocked, as they would come back without
 * end, but zsh can queue the user's traps for them.
 */
static int
show(int (*display)(const sigset_t *users_mask))
{
    static const int faults[] = {SIGSEGV, SIGBUS, SIGILL, SIGFPE, SIGTRAP, SIGABRT};
    int status = NOT_IN_WIDGET;
    sigset_t blocked, users_mask;
    size_t i;

    sigfillset(&blocked);
    for (i = 0; i < sizeof(faults) / sizeof(*faults); i++)
        sigdelset(&blocked, faults[i]);
    sigprocmask(SIG_BLOCK, &blocked, &users_mask);
    queue_signals();
    if (in_widget())
        status = display(&users_mask);
    sigprocmask(SIG_SETMASK, &users_mask, NULL);
    unqueue_signals();
    return status;
}

/*
 * Offers Blood the history, page by page, until it finds a match that the user
 * does not ignore. The search starts where zsh's own $history does.
 */
static int
suggest(const sigset_t *users_mask)
{
    Histent entry = gethistent(addhistnum(curhist, -1, HIST_FOREIGN), GETHIST_UPWARD);
    Patprog ignored = ignored_entries();
    char *buffer = read_buffer(), *history, *text;
    size_t buffer_len = strlen(buffer), len;
    int32_t status;

    do {
        uint64_t at = 0;

        history = read_history(&entry, &len);
        text = zhalloc(len + 1); /* a suggestion is part of an entry */
        do {
            uint32_t written = 0;

            status = BLOOD_TRAPPED;
            if (!blood_zsh_thread_enter()) {
                status = blood_zsh_suggest((uint8_t *)buffer, buffer_len, (uint8_t *)history, len,
                                           &at, (uint8_t *)text, len, &written);
                status = checked(status, written, len);
                blood_zsh_thread_leave();
            }
            text[status == BLOOD_OK ? written : 0] = '\0';
        } while (status == BLOOD_OK && ignored &&
                 is_ignored(ignored, zhtricat(buffer, text, ""), &entry, users_mask));
    } while (status == BLOOD_NO_MATCH && entry);
    if (errflag) { /* ^C or a trap stopped the matcher, so its answer means nothing */
        status = BLOOD_TRAPPED;
        *text = '\0';
    }
    write_postdisplay(text);
    return status == BLOOD_OK ? SHOWN : status == BLOOD_NO_MATCH ? NOTHING_FOUND : FAILED;
}

/*
 * Asks Blood for the regions of the line until it has every fact that they depend on. A line that the
 * user goes on with after an unclosed quote or the like includes what came before.
 */
static int
highlight(UNUSED(const sigset_t *users_mask))
{
    char *before = getsparam("PREBUFFER"), *line = dyncat(before ? before : "", read_buffer());
    struct facts facts = {NULL, 0, 0};
    struct inquiry inquiry;
    int32_t status = BLOOD_TRAPPED;
    uint32_t written = 0;
    size_t size = REPLY_SIZE;
    uint8_t *reply = zhalloc(size);
    int len, hidden = 0, rounds = 0;

    if (before)
        unmetafy(dupstring(before), &hidden);
    unmetafy(line, &len);
    if (!blood_zsh_thread_enter()) {
        begin_inquiry(&inquiry);
        do {
            status = blood_zsh_highlight((uint8_t *)line, len, hidden, facts.bytes, facts.len, reply, size, &written);
            status = checked(status, written, size);
            if (status == BLOOD_OUTPUT_TOO_SMALL)
                reply = zhalloc(size = written);
            else if (status != BLOOD_NEED_FACTS || is_interrupted() || !answer_questions(&inquiry, reply, written, &facts))
                break;
        } while (++rounds < MAX_ROUNDS);
        end_inquiry(&inquiry);
        zfree(facts.bytes, facts.size);
        blood_zsh_thread_leave();
    }
    write_highlights((char *)reply, status == BLOOD_OK ? written : 0);
    return status == BLOOD_OK ? SHOWN : FAILED;
}

static int
bin_blood_suggest(UNUSED(char *nam), UNUSED(char **args), UNUSED(Options ops), UNUSED(int func))
{
    return show(suggest);
}

static int
bin_blood_highlight(UNUSED(char *nam), UNUSED(char **args), UNUSED(Options ops), UNUSED(int func))
{
    return show(highlight);
}

static struct builtin bintab[] = {
    BUILTIN("blood_highlight", 0, bin_blood_highlight, 0, 0, 0, NULL, NULL),
    BUILTIN("blood_suggest", 0, bin_blood_suggest, 0, 0, 0, NULL, NULL),
};

static struct features module_features = {
    bintab, sizeof(bintab) / sizeof(*bintab), NULL, 0, NULL, 0, NULL, 0, 0,
};

/* Refuses to load into any zsh other than the one whose headers built this file. */
int
setup_(UNUSED(Module m))
{
    char *running = getsparam("ZSH_VERSION");

    if (running && !strcmp(running, BLOOD_ZSH_TARGET_VERSION))
        return 0;
    zwarnnam("blood_zsh", "built for zsh %s, not %s", BLOOD_ZSH_TARGET_VERSION,
             running ? running : "an unknown version");
    return 1;
}

int
features_(Module m, char ***features)
{
    *features = featuresarray(m, &module_features);
    return 0;
}

int
enables_(Module m, int **enables)
{
    return handlefeatures(m, &module_features, enables);
}

int
boot_(UNUSED(Module m))
{
    return 0;
}

/*
 * Outside a widget there is nothing to clear: zsh drops region_highlight with
 * each line. POSTDISPLAY is left to whoever called blood_suggest.
 */
int
cleanup_(Module m)
{
    if (in_widget())
        write_highlights("", 0);
    return setfeatureenables(m, &module_features, NULL);
}

/* dyld keeps this image mapped, so the next load would inherit whatever is not reset here. */
int
finish_(UNUSED(Module m))
{
    size_t i;

    for (i = 0; i < sizeof(bintab) / sizeof(*bintab); i++)
        bintab[i].node.flags = 0; /* the `disable` builtin sets DISABLED */
    return 0;
}
