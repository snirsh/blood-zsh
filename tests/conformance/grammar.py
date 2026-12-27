"""Random shell-like lines for fuzz.py. Many are valid, many are cut short or damaged, as while typing."""

COMMANDS = ("ls cat echo print : test [ [[ grep ll la g x empty one self bad semi red cmt sub env2 sudo_u tod quo brace "
            "run ] é myfunc nice f.txt notloaded hashedcmd mytool nosuchcmd GG k=v pwd kill eval true . source "
            "./dir/script ./dir/plain /bin/ls dir dir/ /usr/bin /us ~D ~D/script ~ - always end foreach select "
            "README.txt a.zip x.txt target sub/tool -x $scalar ${phrase} $arr $arr0 $arre $pre $nothing $unset $pathlike").split()
PRECOMMANDS = ("builtin", "command", "exec", "noglob", "sudo", "nice", "env", "nohup", "stdbuf", "-", "doas", "ionice",
               "strace", "time", "nocorrect", "coproc", "!")
OPTIONS = ("-l", "-la", "--long", "--key=value", "-", "--", "-u", "-uroot", "-n", "-n10", "-v", "-p", "-pv", "-i", "-C3",
           "-Hu", "-a", "-e", "-cl", "-x", "-ux", "-c2", "+x", "-k", "-g", "-ie")
PATHS = ("dir/file", "dir/fi", "dir", "dir/", "dir/sub", "/bin/s", "/", "/usr/bin/env", "./plain", "plai", "two\\ words",
         "'two words'", "broken", "broken/x", "~/dir", "~", "~D/file", "~D", "~nobody-here/x", "~root", "dir/black/x", "=ls",
         "=nosuchcmd", "=", "target", "targ", "2", "\\*", "-n", "dir//file", "../world/dir", "é.txt", "\\$foo", "dir/.hid",
         "link/file", "a=b", "sub/tool", "$pathlike/file", "'dir'/file", '"dir/file"', "dir/$'file'", "%1", "%?foo", "@", "/nonexistent/x")
BARE = ("foo", "bar", "42", "a", "b-c", "x:y", "always", "in", "do", "done", "then", "if", "{", "}", "(", ")", "()", "]", "]]",
        "#c", "foo#bar", "GG", "G", "ls", "é", "\u05d0\u05d1", "\U0001f600", "a,b", "{a,b}", "{1..3}", "k=v", "^", "%", "a%?b", "=(", "&", "|")
GLOBS = ("*", "?", "*.txt", "dir/*", "**/x", "[a-z]*", "<->", "<1-9>", "x<->y", "*(.)", "*(e:': > RAN':)", "(a|b)*", "a#", "^x", "~x*",
         "foo*bar?", "$scalar*", "~[dyn]", "*(+myfunc)")
SCALARS = ("scalar", "phrase", "nothing", "number", "pathlike", "tilde", "star", "word", "brace", "ali", "glob", "danger", "tick",
           "assign", "paren", "hist", "arr", "arr0", "arre", "pre", "assoc", "int", "unset", "PWD", "HOME", "path", "1", "0", "10", "status")
SPECIALS = ("$$", "$?", "$#", "$*", "$@", "$-", "$!", "$_", "$", "$#arr", "$+scalar", "$~star", "$=phrase", "$^arr", "$scalar[1]",
            "$arr[(r)x]", "$assoc[$(: > RAN)]", "$$foo", "${", "${}", "$[1+2]", "$~", "$==x")
OPERATORS = ("<", ">", ">>", ">|", ">!", ">>|", ">>!", ">&", "&>", "&>>", "<<<", "<<", "<<-", "<&", "<>", ">&|", "2>", "2>&", "10>", "1<", "&>!", "<&-")
SEPARATORS = (";", ";", ";", "&", "&&", "||", "|", "|", "|&", "&!", "&|", "\n", "\n", ";;", "; ;", ";\n", "\n\n")
HISTORY = ("!!", "!foo", "!$", "!", "!=", "!(", "!{x}", "^a^b", "!-1", "!?x")
DAMAGE = " \t\n'\"`$(){}[]<>|&;\\*?~=!#%^-/:@,.+0aZ\u00e9"


class Grammar:
    def __init__(self, random):
        self.random, self.pick, self.depth = random, random.choice, 0

    def chance(self, share):
        return self.random.random() < share

    def some(self, low, high):
        return range(self.random.randint(low, high))

    def nested(self, make, otherwise="ls"):
        """`make()` one level deeper, or something short once that is deep enough."""
        if self.depth >= 3:
            return otherwise
        self.depth += 1
        try:
            return make()
        finally:
            self.depth -= 1

    def space(self):
        return self.pick((" ",) * 12 + ("  ", "\t", " \\\n", "\\\n", " \t "))

    def line(self):
        self.depth = 0
        if self.chance(0.02):
            return "".join(self.pick(DAMAGE) for _ in self.some(1, 25))
        text = self.pick(("", "", "", "", " ", "  ", "\n")) + self.list(3)
        if self.chance(0.35):
            text = text[:self.random.randint(1, max(1, len(text)))]
        for _ in self.some(0, 2) if self.chance(0.25) else ():
            at = self.random.randint(0, len(text))
            text = self.pick((text[:at] + self.pick(DAMAGE) + text[at:], text[:at] + text[at + 1:], text[:at] + text[at + 1:at + 2] * 2 + text[at + 1:]))
        return text[:250] or "ls"

    def list(self, most=2):
        text = self.pipeline()
        for _ in self.some(0, most - 1):
            text += self.pick(("", " ")) + self.pick(SEPARATORS) + self.pick(("", " ", " ")) + self.pipeline()
        return text + self.pick(("", "", "", ";", " ", " # note", " #", "&"))

    def pipeline(self):
        kinds = (self.simple,) * 14 + (self.compound,) * 4 + (self.function, self.assignments, self.arithmetic, self.condition)
        return self.nested(self.pick(kinds), "echo x")

    def simple(self):
        words = [self.assignment() for _ in self.some(1, 2)] if self.chance(0.15) else []
        while self.chance(0.25):
            words.append(self.pick(PRECOMMANDS))
            words += [self.pick(OPTIONS) for _ in self.some(0, 2)]
            if self.chance(0.2):
                words.append(self.word())
        words.append(self.pick(COMMANDS) if self.chance(0.85) else self.word())
        words += [self.argument() for _ in self.some(0, 4)]
        for _ in self.some(1, 2) if self.chance(0.25) else ():
            words.insert(self.random.randint(0, len(words)), self.redirection())
        return "".join(word + self.space() for word in words[:-1]) + words[-1]

    def argument(self):
        return self.pick(OPTIONS) + (self.word() if self.chance(0.1) else "") if self.chance(0.25) else self.word()

    def word(self):
        return "".join(self.part() for _ in range(self.pick((1, 1, 1, 1, 2, 2, 3))))

    def part(self):
        kind = self.random.randrange(20)
        if kind < 4: return self.pick(BARE)
        if kind < 8: return self.pick(PATHS)
        if kind < 10: return self.pick(GLOBS)
        if kind == 10: return "'" + self.pick(("", "a b", "$x", "foo''bar", "\\", "*", "a\nb", "!x")) + "'"
        if kind < 13: return self.nested(self.double_quoted, '"x"')
        if kind == 13: return "$'" + self.pick(("", "a\\nb", "\\x41", "\\xzz", "\\u00e9", "\\uzz", "\\101", "\\'", "\\U1F600", "\\x")) + "'"
        if kind == 14: return self.parameter()
        if kind == 15: return self.nested(lambda: "$(" + self.list() + ")", "$(ls)")
        if kind == 16: return self.nested(self.backquoted, "`ls`")
        if kind == 17: return self.nested(self.arithmetic_expansion, "$((1))")
        if kind == 18: return self.nested(lambda: self.pick(("<(", ">(", "=(")) + self.list() + ")", "<(ls)")
        return self.pick(HISTORY) if self.chance(0.4) else "\\" + self.pick(DAMAGE)

    def parameter(self):
        name = self.pick(SCALARS)
        return self.pick(("$" + name, "$" + name, "${" + name + "}", "${" + name + ":-" + self.nested(self.word, "x") + "}",
                          "${(z)" + name + "}", "${#" + name + "}", "${" + name + "[1]}", self.pick(SPECIALS)))

    def double_quoted(self):
        parts = ("text ", " ", "\\\"", "\\$", "\\\\", "\\`", "\\x", "'", "*", "!", "!x", "!=", "dir/file", "$", "\n", "\\!")
        text = "".join(self.pick((self.pick(parts), self.pick(parts), self.parameter(), "$(" + self.list(1) + ")",
                                  self.backquoted(), self.arithmetic_expansion())) for _ in self.some(0, 4))
        return '"' + text + '"'

    def backquoted(self):
        text = self.list(1)
        return "`" + text.replace("\\", "\\\\").replace("`", "\\`") + "`" if self.chance(0.8) else "`" + text + "`"

    def expression(self):
        parts = ("1", "x", " + ", "*", "$x", "(2)", "(", ")", "'", '"', "{", "}", "!", "!!", "@", " ", "\\", "<", "`ls`", "$(ls)", "$((3))", "[1]")
        return "".join(self.pick(parts) for _ in self.some(0, 5))

    def arithmetic_expansion(self):
        return "$((" + self.expression() + self.pick(("))", "))", "))", ") )", ")", ""))

    def arithmetic(self):
        return "((" + self.expression() + self.pick(("))", "))", ")", ""))

    def condition(self):
        words = [self.pick(("-n", "-f", "!", "(", ")", "&&", "||", "==", "=~", "<", ">", "-nt")) if self.chance(0.4) else self.word()
                 for _ in self.some(1, 5)]
        return self.pick(("[[ ", "[[ ", "[ ")) + " ".join(words) + self.pick((" ]]", " ]]", " ]", ""))

    def redirection(self):
        target = self.pick((self.word, lambda: self.pick(PATHS), lambda: self.pick(("1", "2", "p", "-", "EOF", "/dev/null", "*"))))()
        return self.pick(("", "", "", "", "{fd}")) + self.pick(OPERATORS) + self.pick(("", "", " ")) + target

    def assignment(self):
        name = self.pick(("a", "foo", "A_1", "a[1]", "a[x y]", "42", "é", "k", "path"))
        value = self.pick((self.word, self.word, lambda: "", lambda: "(" + " ".join(self.word() for _ in self.some(0, 3)) + ")",
                           lambda: "(\n" + self.word() + "\n)", lambda: "( a ; b )"))()
        return name + self.pick(("=", "=", "=", "+=")) + value

    def assignments(self):
        return " ".join(self.assignment() for _ in self.some(1, 3))

    def function(self):
        head = self.pick(("()", "f()", "f ()", "f g ()", "function f", "function", "function f()", "function f g"))
        return head + " " + self.pick(("{ " + self.list(1) + " }", "( " + self.list(1) + " )", self.simple()))

    def compound(self):
        one, two, words = self.list(1), self.list(1), " ".join(self.word() for _ in self.some(0, 3))
        end = self.pick(("; ", "\n", " ; ", " "))
        return self.pick((
            "{ " + one + end + "}", "{ " + one + end + "} always { " + two + end + "}", "(" + one + ")", "( " + one + " )",
            "if " + one + end + "then " + two + end + "fi", "if " + one + end + "then " + two + end + "else " + one + end + "fi",
            "if " + one + end + "then " + two + end + "elif " + one + end + "then ls" + end + "fi", "if [[ -n x ]] { " + one + " }",
            "while " + one + end + "do " + two + end + "done", "until " + one + end + "do " + two + end + "done",
            "for i in " + words + end + "do " + one + end + "done", "for i (" + words + ") " + one, "for ((i=0;i<3;i++)) { " + one + " }",
            "foreach i (" + words + ")\n" + one + "\nend", "repeat " + self.pick(("3", "$number", '"2"')) + end + "do " + one + end + "done",
            "repeat 3 " + one, "case x in " + self.pick(("a)", "(a|b)", "*)", "(*)")) + " " + one + self.pick((";;", ";&", " ;; ")) + " esac",
            "select i in " + words + end + "do " + one + end + "done", "coproc " + one, "time (" + one + ")"))
