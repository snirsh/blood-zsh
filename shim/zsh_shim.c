/*
 * zsh module ABI on one side, the Blood exports on the other. This file only
 * marshals bytes; every decision about their content belongs in blood/core.
 */
#define IMPORTING_MODULE_zshQsmain 1
#include "zsh.mdh"

#include "blood_zsh.h"

/* Builtin exit statuses. */
enum {
    SHOWN = 0,
    BLOOD_FAILED = 1, /* Blood trapped or refused: our display state was cleared */
    NOT_IN_WIDGET = 2 /* no writable ZLE state here: nothing was touched */
};

/* blood/ffi.blood's OK. A trapped call returns 0. */
#define BLOOD_OK 1

/* The longest result a Blood export may write. */
#define SCRATCH_SIZE 4096

/* Marks the region_highlight entries that belong to this module. */
#define MEMO " memo=blood-zsh"

/* POSTDISPLAY as zsh reported it after our last write. Any other text there is not ours. */
static char *shown;

typedef int32_t (*blood_export)(const uint8_t *, size_t, uint8_t *, size_t, uint32_t *);

/*
 * ZLE's parameters are special and exist only while a widget runs, so ordinary
 * parameters that share their names never match. `private` ones are special too,
 * but hidden. This calls gethashnode2 rather
 * than paramtab->getnode because zsh is arm64e: it may sign the function
 * pointers it stores, and arm64 code cannot call a signed pointer.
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

/* Returns the raw bytes of BUFFER on zsh's heap, which zsh frees after the widget. */
static char *
read_buffer(int *len)
{
    char *value = getsparam("BUFFER");

    return unmetafy(dupstring(value ? value : ""), len);
}

/*
 * Replaces our own text only: other widgets keep part of the user's line in
 * POSTDISPLAY, as narrow-to-region does. setsparam takes over the new value.
 */
static void
write_postdisplay(char *text, int len)
{
    char *current = getsparam("POSTDISPLAY");
    int occupied = current && *current;

    if (occupied && (!shown || strcmp(current, shown)))
        return;
    if (occupied || len) /* zsh 5.9 leaks the old value if both are empty */
        setsparam("POSTDISPLAY", metafy(text, len, META_DUP));
    zsfree(shown);
    shown = ztrdup(getsparam("POSTDISPLAY"));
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

/* Returns the number of bytes written to `out`, or -1 if Blood trapped or refused. */
static int
call_blood(blood_export export, const char *in, int in_len, char *out)
{
    uint32_t written = 0;
    int32_t status, trap;

    if (blood_zsh_thread_enter())
        return -1;
    status = export((const uint8_t *)in, in_len, (uint8_t *)out, SCRATCH_SIZE, &written);
    trap = blood_zsh_last_trap_code();
    blood_zsh_thread_leave();
    return trap || status != BLOOD_OK || written > SCRATCH_SIZE ? -1 : (int)written;
}

/*
 * zsh runs builtins with signals unqueued, so without the queue a user's trap
 * could run inside an allocation, in zsh or in Blood, and corrupt the heap.
 */
static int
show(blood_export export, void (*write)(char *, int))
{
    char out[SCRATCH_SIZE], *buffer;
    int len, written, status = NOT_IN_WIDGET;

    queue_signals();
    if (in_widget()) {
        buffer = read_buffer(&len);
        written = call_blood(export, buffer, len, out);
        write(out, written < 0 ? 0 : written);
        status = written < 0 ? BLOOD_FAILED : SHOWN;
    }
    unqueue_signals();
    return status;
}

static int
bin_blood_suggest(UNUSED(char *nam), UNUSED(char **args), UNUSED(Options ops), UNUSED(int func))
{
    return show(blood_zsh_suggest, write_postdisplay);
}

static int
bin_blood_highlight(UNUSED(char *nam), UNUSED(char **args), UNUSED(Options ops), UNUSED(int func))
{
    return show(blood_zsh_highlight, write_highlights);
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

/* Outside a widget there is nothing to clear: zsh drops both parameters with each line. */
int
cleanup_(Module m)
{
    if (in_widget()) {
        write_postdisplay("", 0);
        write_highlights("", 0);
    }
    return setfeatureenables(m, &module_features, NULL);
}

/* dyld keeps this image mapped, so the next load would inherit whatever is not reset here. */
int
finish_(UNUSED(Module m))
{
    size_t i;

    for (i = 0; i < sizeof(bintab) / sizeof(*bintab); i++)
        bintab[i].node.flags = 0; /* the `disable` builtin sets DISABLED */
    zsfree(shown);
    shown = NULL;
    return 0;
}
