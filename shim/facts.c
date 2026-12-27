/*
 * See facts.h. Strings are in zsh's metafied encoding except in questions and answers.
 *
 * zsh is arm64e and may sign the function pointers in its structs, and this arm64 code cannot call a
 * signed pointer. So tables are read with gethashnode and the like, never through their own methods.
 */
#define IMPORTING_MODULE_zshQsmain 1
#include "zsh.mdh"

#include <pthread.h>

#include "facts.h"

/*
 * Does what `emulate -L zsh` does, which the original starts with: it resets the options that change
 * how zsh reads a line, and keeps the others. Errors in what the user has typed are not printed.
 */
void
begin_inquiry(struct inquiry *inquiry)
{
    memcpy(inquiry->options, opts, OPT_SIZE);
    inquiry->emulation = emulation;
    inquiry->noerrs = noerrs;
    inquiry->errflag = errflag;
    inquiry->inwhat = inwhat; /* zsh's lexer leaves these three changed */
    inquiry->tokfd = tokfd;
    inquiry->nocorrect = nocorrect;
    inquiry->patterns = savepatterndisables();
    emulate("zsh", 0, &emulation, opts);
    opts[XTRACE] = 0;
    opts[EXTENDEDGLOB] = 1;
    opts[NOMATCH] = 0;
    opts[PATHDIRS] = inquiry->options[PATHDIRS];
    noerrs = 1;
    restorepatterndisables(0);
}

void
end_inquiry(const struct inquiry *inquiry)
{
    memcpy(opts, inquiry->options, OPT_SIZE);
    emulation = inquiry->emulation;
    noerrs = inquiry->noerrs;
    errflag = inquiry->errflag | (errflag & ERRFLAG_INT);
    inwhat = inquiry->inwhat;
    tokfd = inquiry->tokfd;
    nocorrect = inquiry->nocorrect;
    restorepatterndisables(inquiry->patterns);
}

int
is_interrupted(void)
{
    sigset_t waiting;

    return !sigpending(&waiting) && sigismember(&waiting, SIGINT);
}

static void
add_bytes(struct facts *facts, const void *bytes, size_t len)
{
    if (facts->size - facts->len < len) {
        facts->size = 2 * facts->size + len + 1024;
        facts->bytes = zrealloc(facts->bytes, facts->size);
    }
    if (len)
        memcpy(facts->bytes + facts->len, bytes, len);
    facts->len += len;
}

static void
add_field(struct facts *facts, const char *text)
{
    char *copy = dupstring(text);
    uint32_t field_len;
    int len;

    unmetafy(copy, &len);
    field_len = len;
    add_bytes(facts, &field_len, sizeof(field_len));
    add_bytes(facts, copy, len);
}

/*
 * zsh's lexer handles `$(...)` by recursion, and at each `((` it first tries to read the rest as
 * arithmetic. So deep nesting overflows the stack, and ((((...]x]x takes quadratic time and more. The
 * original crashes or hangs on the same texts. The factors are upper bounds of what each nesting
 * construct was measured to need: `$[`, a quote inside of `${`, and in a substitution any character. With
 * a stack of 8 MB, a text without substitutions passes with 40,000 of the former two, and one with any
 * passes up to about 45 KB.
 */
static int
is_safe_to_lex(const char *text)
{
    pthread_t self = pthread_self();
    size_t length, openers = 0, maths = 0, commands = 0, parameters = 0, levels = 0, left;
    const char *s;

    for (s = text; *s; s++) {
        openers += *s == '(' || *s == '{';
        commands += *s == '(' && s > text && strchr("$<>=", s[-1]) != NULL;
        maths += *s == '(' && s[1] == '(';
        parameters += *s == '$' && s[1] == '{';
        levels += (*s == '$' && s[1] == '[') || (*s == '"' && parameters);
    }
    length = s - text;
    if (maths * length > 4000000)
        return 0;
    left = (char *)__builtin_frame_address(0) -
           ((char *)pthread_get_stackaddr_np(self) - pthread_get_stacksize_np(self));
    return (commands ? 650 * openers + 180 * length : 200 * levels) < left;
}

/* ${(z)text}, or ${(zZ+c+)text} if the user has INTERACTIVE_COMMENTS on. */
static void
add_words(const struct inquiry *inquiry, char *text, struct facts *facts)
{
    int comments = inquiry->options[INTERACTIVECOMMENTS] ? LEXFLAGS_COMMENTS_KEEP : 0;
    LinkList words;
    LinkNode word;

    if (!is_safe_to_lex(text))
        return;
    words = bufferwords(NULL, text, NULL, LEXFLAGS_ACTIVE | comments);
    for (word = firstnode(words); word; incnode(word))
        if (*(char *)getdata(word))
            add_field(facts, getdata(word));
}

/* The body of an alias if its flags are exactly `flags`, which a disabled one's are not. */
static char *
alias_body(HashTable table, const char *name, int flags)
{
    Alias alias = (Alias)gethashnode2(table, name);

    return alias && alias->node.flags == flags ? alias->text : NULL;
}

/* What ${+commands[name]} says. Like that, it first reads all of $PATH if the user has HASH_LIST_ALL on. */
static int
is_hashed_command(const char *name)
{
    if (gethashnode2(cmdnamtab, name))
        return 1;
    if (unset(HASHLISTALL) || !*pathchecked)
        return 0;
    for (; *pathchecked; pathchecked++)
        hashdir(pathchecked);
    return gethashnode2(cmdnamtab, name) != NULL;
}

static const char *
command_type(char *name, int with_aliases)
{
    char *dot = strrchr(name, '.');

    if (with_aliases && alias_body(aliastab, name, ALIAS_GLOBAL))
        return "global alias";
    if (with_aliases && alias_body(aliastab, name, 0))
        return "alias";
    if (dot && dot > name && alias_body(sufaliastab, dot + 1, ALIAS_SUFFIX))
        return "suffix alias";
    if (gethashnode(reswdtab, name))
        return "reserved";
    if (gethashnode(shfunctab, name))
        return "function";
    if (gethashnode(builtintab, name))
        return "builtin";
    if (is_hashed_command(name) || findcmd(name, 1, 0))
        return "command";
    return "none";
}

/* The words of ${=value}. zsh marks those that are empty because of a separator other than white space. */
static void
add_split(char *value, struct facts *facts)
{
    char **word = sepsplit(dupstring(value), NULL, 0, 1);

    for (; *word; word++)
        if (**word)
            add_field(facts, strcmp(*word, nulstring) ? *word : "");
}

/*
 * What an ordinary parameter stands for. This uses gethashnode2 and not getparam, which would load
 * the module of an autoloaded parameter; those are all special.
 */
static void
add_parameter(const struct inquiry *inquiry, char *name, struct facts *facts)
{
    Param pm = (Param)gethashnode2(paramtab, name);
    struct value buffer;
    Value value;
    char **elements;

    if (idigit(*name) || (pm && pm->node.flags & (PM_AUTOLOAD | PM_SPECIAL)))
        return;
    add_field(facts, "");
    if (!pm || pm->node.flags & PM_UNSET)
        return;
    if (PM_TYPE(pm->node.flags) == PM_ARRAY || PM_TYPE(pm->node.flags) == PM_HASHED) {
        elements = PM_TYPE(pm->node.flags) == PM_ARRAY ? getaparam(name) : gethparam(name);
        for (; elements && *elements; elements++)
            if (**elements)
                add_field(facts, *elements);
    } else if ((value = fetchvalue(&buffer, &name, 1, 0))) {
        char *text;

        value->flags |= VALFLAG_SUBST; /* pads and folds as `typeset -L`, `-u` and the like ask for */
        text = getstrvalue(value);
        if (inquiry->options[SHWORDSPLIT])
            add_split(text, facts);
        else if (*text)
            add_field(facts, text);
    }
}

/*
 * Copies the word with some room before and behind it on zsh's heap. shtokenize reads past the end of a
 * text that ends in `<`. parse_subst_string goes on with a text that a longer one has replaced, which
 * zsh unmaps if nothing else is in the same part of the heap.
 */
static char *
copy_with_room(const char *word)
{
    return strcpy((char *)hcalloc(strlen(word) + 32) + 8, word);
}

/*
 * ${(Q)${~word}}, as the original expands a word that may be a path. `$` and backquotes are parsed but
 * not executed. Unlike there, ~[name] stays as it is, because zsh would call the user's
 * zsh_directory_name for it.
 */
static char *
expand_word(char *word)
{
    if (!*word || !is_safe_to_lex(word))
        return word;
    word = copy_with_room(word);
    shtokenize(word);
    remnulargs(word);
    if (!(word[0] == Tilde && word[1] == Inbrack && strchr(word + 2, Outbrack)))
        filesubstr(&word, 0);
    word = copy_with_room(word);
    parse_subst_string(word);
    errflag &= ~ERRFLAG_ERROR;
    remnulargs(word);
    untokenize(word);
    return word;
}

static void
add_file(char *path, struct facts *facts)
{
    struct stat info;
    char *raw = unmeta(path);

    if (!raw || lstat(raw, &info))
        return;
    add_bytes(facts, "e", 1);
    if (S_ISLNK(info.st_mode) && stat(raw, &info))
        return;
    if (S_ISDIR(info.st_mode))
        add_bytes(facts, "d", 1);
    if (!access(raw, X_OK))
        add_bytes(facts, "x", 1);
}

/*
 * Only `pattern` counts as one, so the prefix cannot bring in a qualifier that runs code. To look at a
 * path of PATH_MAX bytes or more, zsh changes to its directory, and does not always come back. If the
 * way back is not open, as in a directory that the user may not enter, only short paths are looked for.
 */
static int
matches(const char *prefix, const char *pattern)
{
    LinkList files = newlinklist();
    int here = open(".", O_SEARCH | O_CLOEXEC);

    if (here < 0 && strlen(prefix) + 3 * NAME_MAX >= PATH_MAX)
        return 0;
    addlinknode(files, dyncat(prefix, pattern));
    zglob(files, firstnode(files), 0);
    if (here >= 0) {
        fchdir(here);
        close(here);
    }
    return firstnode(files) != NULL;
}

/*
 * Whether ${prefix}*(NY1) matches a file, or ${prefix}*(NY1-*,NY1-/) for `runnable` ones. Y1 stops at
 * the first match, but in a directory of 10,000 files a search in vain takes some milliseconds. If no
 * file has a prefix, none has a longer one, so this remembers it for the keys that follow. Two seconds
 * are enough for them, and some directories, such as /dev, change without a trace.
 */
static int
prefix_exists(char *prefix, int runnable)
{
    static const char any[] = {Star, Inpar, 'N', 'Y', '1', Outpar, 0};
    static const char run[] = {Star, Inpar, 'N', 'Y', '1', Dash, Star, ',', 'N', 'Y', '1', Dash, '/', Outpar, 0};
    static char missing[PATH_MAX];
    static struct stat missing_in;
    static time_t missing_until;
    char *slash = strrchr(prefix, '/'), *name = slash ? slash + 1 : prefix;
    struct stat in;

    /* zsh overflows its stack at some 16,000 slashes. */
    if (strlen(prefix) >= sizeof(missing) || is_interrupted() ||
        stat(slash ? unmeta(dupstrpfx(prefix, name - prefix)) : ".", &in))
        return 0;
    if (*missing && time(NULL) < missing_until && strpfx(missing, prefix) && !strchr(prefix + strlen(missing), '/') &&
        in.st_dev == missing_in.st_dev && in.st_ino == missing_in.st_ino &&
        in.st_ctimespec.tv_sec == missing_in.st_ctimespec.tv_sec &&
        in.st_ctimespec.tv_nsec == missing_in.st_ctimespec.tv_nsec)
        return 0;
    *missing = '\0';
    if (runnable && matches(prefix, run))
        return 1;
    if (matches(prefix, any))
        return !runnable;
    if (*name) { /* `*` leaves out hidden files, but `.*` does not */
        strcpy(missing, prefix);
        missing_in = in;
        missing_until = time(NULL) + 2;
    }
    return 0;
}

/* The length of each character in the text as ZLE counts them: a byte that is part of none counts as one. */
static void
add_characters(char *text, struct facts *facts)
{
    mbstate_t state;
    int len;

    if (MB_CUR_MAX == 1)
        return;
    unmetafy(text, &len);
    memset(&state, 0, sizeof(state));
    while (len) {
        size_t size = mbrtowc(NULL, text, len, &state);
        uint8_t length = size;

        if (size == 0 || size == MB_INVALID || size == MB_INCOMPLETE) {
            length = 1;
            memset(&state, 0, sizeof(state));
        }
        add_bytes(facts, &length, 1);
        text += length;
        len -= length;
    }
}

static void
add_options(const struct inquiry *inquiry, char *names, struct facts *facts)
{
    char *name, *rest = dupstring(names);

    while ((name = strsep(&rest, " "))) {
        int option = optlookup(name);
        int is_on = option < 0 ? !inquiry->options[-option] : option && inquiry->options[option];

        add_bytes(facts, is_on ? "1" : "0", 1);
    }
}

/* The value of a parameter that Blood names itself. The user's text never gets here. */
static void
add_value(char *name, struct facts *facts)
{
    Param pm = (Param)gethashnode2(paramtab, name);
    char **keys, **values, *text;

    if (!pm || pm->node.flags & PM_UNSET)
        return;
    switch (PM_TYPE(pm->node.flags)) {
    case PM_HASHED:
        keys = gethkparam(name);
        values = gethparam(name);
        for (; keys && values && *keys && *values; keys++, values++) {
            add_field(facts, *keys);
            add_field(facts, *values);
        }
        break;
    case PM_ARRAY:
        for (values = getaparam(name); values && *values; values++)
            add_field(facts, *values);
        break;
    default:
        if ((text = getsparam(name)))
            add_field(facts, text);
    }
}

static void
add_answer(const struct inquiry *inquiry, int question, char *text, struct facts *facts)
{
    const char *answer = "";

    switch (question) {
    case 'w':
        add_words(inquiry, text, facts);
        return;
    case 'p':
        add_parameter(inquiry, text, facts);
        return;
    case 'f':
        add_file(text, facts);
        return;
    case 'o':
        add_options(inquiry, text, facts);
        return;
    case 'v':
        add_value(text, facts);
        return;
    case 'm':
        add_characters(text, facts);
        return;
    case 't':
    case 'u':
        answer = command_type(text, question == 't');
        break;
    case 'a':
        answer = alias_body(aliastab, text, 0);
        break;
    case 'g':
        answer = alias_body(aliastab, text, ALIAS_GLOBAL) ? "1" : "";
        break;
    case 'e':
        answer = expand_word(text);
        break;
    case 'x':
    case 'c':
        answer = prefix_exists(text, question == 'c') ? "1" : "";
        break;
    case 'n':
        *itype_end(text, IIDENT, 0) = '\0';
        answer = text;
        break;
    }
    if (answer && *answer) {
        char *copy = dupstring(answer);
        int len;

        unmetafy(copy, &len);
        add_bytes(facts, copy, len);
    }
}

int
answer_questions(const struct inquiry *inquiry, const uint8_t *questions, size_t len, struct facts *facts)
{
    const size_t head = 1 + sizeof(uint32_t); /* the letter and the length */

    if (!len)
        return 0;
    while (len) {
        uint32_t text_len, answer_len = 0;
        size_t answer_at;

        if (len < head || is_interrupted())
            return 0;
        memcpy(&text_len, questions + 1, sizeof(text_len));
        if (text_len > len - head)
            return 0;
        add_bytes(facts, questions, head + text_len);
        answer_at = facts->len;
        add_bytes(facts, &answer_len, sizeof(answer_len));
        /* zsh's lexer gets slow on a heap with much on it, because hrealloc goes through all of it. */
        pushheap();
        add_answer(inquiry, *questions, metafy((char *)questions + head, text_len, META_HEAPDUP), facts);
        popheap();
        answer_len = facts->len - answer_at - sizeof(answer_len);
        memcpy(facts->bytes + answer_at, &answer_len, sizeof(answer_len));
        questions += head + text_len;
        len -= head + text_len;
    }
    return 1;
}
