/*
 * Answers the questions of blood/core/facts.blood from zsh's own tables. The formats of questions and
 * answers are described there.
 *
 * Nothing here forks, runs a command or calls a function of the user, whatever a question's text is.
 */
#include <stddef.h>
#include <stdint.h>

/* The answers so far. Starts as all zeros; the caller frees `bytes` with zfree. */
struct facts {
    uint8_t *bytes;
    size_t len, size;
};

/* zsh's state while it answers. The user's options are not in force then. */
struct inquiry {
    char options[OPT_SIZE];
    int emulation, noerrs, errflag, inwhat, tokfd, nocorrect;
    unsigned int patterns; /* those that `disable -p` has turned off */
};

/*
 * Signals must be blocked or queued from begin_inquiry to end_inquiry, or a trap of the user would run
 * with the wrong options.
 */
void begin_inquiry(struct inquiry *inquiry);
void end_inquiry(const struct inquiry *inquiry);

/* Whether ^C waits. The caller should stop then, as nothing else can. */
int is_interrupted(void);

/* Appends each question with its answer to `facts`. Returns 0 if there is none, if one is cut short, or on ^C. */
int answer_questions(const struct inquiry *inquiry, const uint8_t *questions, size_t len, struct facts *facts);
