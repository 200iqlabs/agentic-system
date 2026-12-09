r"""
Reading a shell command into its simple commands — the one home of it, standard library only.

A hook that stands before a Bash or PowerShell call has the text of a command and needs to know what it
runs: the program of each simple command, its words, what chains it to the next, and the code a shell or an
interpreter gets inline. A hook that needs it loads this module
instead of keeping a reader of its own.

    words(command)      the words of a command, quotes taken off, and the breaks between its simple commands;
                        the body of a here-document (`<<EOF … EOF`, `<<-`, a quoted delimiter) is one quoted
                        word of the command that owns it, marked `heredoc`, never a run of commands of its
                        own; `escapes=True` reads a backslash outside quotes as bash does (`\;` is `;`,
                        `a\ b` one word) — PowerShell, where a backslash separates paths, keeps the default
    segments(parts)     the simple commands (`Segment`), and whether the command's nesting cannot be read
    program_at(words)   the index of a simple command's program — past assignments and wrappers such as
                        `timeout` — and whether an assignment or `env` stood in front of it
    base(text)          a program's name as a path names it: the last part, lower case, no `.exe`/`.cmd`/`.bat`
    inline_code(…)      the code a shell or an interpreter gets inline (`bash -c "…"`, `cmd /c …`, Python's `-c`)
                        or on its standard input from a here-document (`bash <<EOF`, `python - <<EOF`)

It reads text and nothing else: no file, no process, no git. It is a reading, not a shell — a variable, a
function or a name built from pieces stays what it looks like, and a hook that needs to know more says so
itself (an unknown folder, a target it cannot name) rather than guess. How a tool loads a module of this
folder: tools/README.md → *What the template exports as a library*.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

JOIN = re.compile(r"(?:\\|`)\r?\n")          # a line continued with `\` or PowerShell's backtick
BREAKS = set(";|&()\n`")                      # end a simple command
BOUNDS = set("[],")                           # end a word only: the items of a list in code (`["claude", "-p"]`) —
                                              # but not inside the word's own braces or brackets (`{a,b}`, `a[12]`)
OPENS, CLOSES = ("(", "$("), (")",)
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
DURATION = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")
DRIVE = re.compile(r"^/([a-zA-Z])(?=/|$)")    # Git Bash's /c/… for C:/…
WRAPPERS = {"timeout", "env", "nohup", "exec", "time", "command", "nice", "stdbuf", "sudo", "xargs"}
MOVES = {"cd", "chdir", "pushd", "set-location", "sl", "push-location"}
RETURNS = {"popd", "pop-location"}
SHELLS = {"bash", "sh", "zsh", "dash", "pwsh", "powershell", "cmd"}
INTERPRETERS = {"python", "python3", "py", "node", "ruby", "perl"}
INLINE = {"-c", "/c", "-e", "-command", "--command"}
ODD_WORDS = {"case", "esac"}                   # a `case` pattern's `)` closes no parenthesis
DEPTH = 3                                      # how many levels of inline code a hook follows


@dataclass
class Word:
    text: str
    quoted: bool
    heredoc: bool = False   # the body of a here-document: text the command gets on its standard input


@dataclass
class Break:
    kind: str           # `&&`, `||`, `;`, `|`, `&`, `(`, `$(`, `)`, a line break or a backtick


@dataclass
class Segment:
    words: list[Word]
    before: list[str]   # every break since the simple command before it
    after: str | None   # the first break after it
    depth: int          # how many parentheses it stands in


def heredoc_delimiter(s: str, i: int) -> tuple[str, int]:
    """The delimiter word after `<<` — bare, quoted or escaped (`'EOF'`, `"EOF"`, `\\EOF`) — and the index past it."""
    if s[i:i + 1] in ("'", '"'):
        end = s.find(s[i], i + 1)
        return (s[i + 1:end], end + 1) if end > 0 else (s[i + 1:], len(s))
    j = i
    while j < len(s) and s[j] not in " \t\r\n;|&()<>`":
        j += 1
    return s[i:j].lstrip("\\"), j


def heredoc_body(s: str, i: int, delimiter: str, strip_tabs: bool) -> tuple[str, int]:
    """The lines from `i` up to the line that is the delimiter alone, and the index past that line; with no such
    line, the rest of the text, as a shell takes it. `<<-` takes leading tabs off every line."""
    lines: list[str] = []
    while i < len(s):
        j = s.find("\n", i)
        line = s[i:] if j < 0 else s[i:j]
        line = line.lstrip("\t") if strip_tabs else line
        i = len(s) if j < 0 else j + 1
        if line.rstrip("\r") == delimiter:
            return "\n".join(lines), i
        lines.append(line)
    return "\n".join(lines), len(s)


def words(command: str, escapes: bool = False) -> list[Word | Break]:
    """The words of a command, quotes taken off, and the breaks between its simple commands."""
    s = JOIN.sub(" ", command)
    out: list[Word | Break] = []
    buf: list[str] = []
    quote, quoted, open_word = None, False, False
    brace = bracket = 0                    # `{` and `[` open in the word being read
    pending: list[tuple[str, bool]] = []   # here-documents opened on this line, whose bodies start after it

    def flush() -> None:
        nonlocal buf, quoted, open_word, brace, bracket
        if open_word:
            out.append(Word("".join(buf), quoted))
        buf, quoted, open_word = [], False, False
        brace = bracket = 0

    i = 0
    while i < len(s):
        c, nxt = s[i], s[i + 1:i + 2]
        if quote:
            if c == "\\" and quote == '"' and nxt in ('"', "\\"):
                buf.append(nxt)
                i += 2
                continue
            if c == quote:
                quote = None
            else:
                buf.append(c)
        elif c in "'\"":
            quote, quoted, open_word = c, True, True
        elif escapes and c == "\\" and nxt:
            buf.append(nxt)            # bash: the next character, literally — `\;` is `;`, `\ ` no split
            quoted, open_word = True, True
            i += 2
            continue
        elif c in " \t\r":
            flush()
        elif c == "&" and (s[i - 1:i] == ">" or nxt == ">"):
            buf.append(c)              # a redirection, `2>&1` or `&>`, not a break
            open_word = True
        elif c == "<" and nxt == "<" and s[i + 2:i + 3] != "<" and s[i - 1:i] != "<":
            flush()                    # a here-document; `<<<` is a here-string, an ordinary word
            i += 2
            strip_tabs = s[i:i + 1] == "-"
            i += 1 if strip_tabs else 0
            while s[i:i + 1] in (" ", "\t"):
                i += 1
            delimiter, i = heredoc_delimiter(s, i)
            if delimiter:
                pending.append((delimiter, strip_tabs))
            continue
        elif c in BREAKS or (c == "$" and nxt == "("):
            flush()
            if c == "\n" and pending:
                end = i + 1            # the bodies follow the line, in the order the line opened them
                for delimiter, strip_tabs in pending:
                    body, end = heredoc_body(s, end, delimiter, strip_tabs)
                    out.append(Word(body, True, True))
                pending = []
                out.append(Break("\n"))
                i = end
                continue
            if c == "$":
                kind = "$("
                i += 1
            elif c in "&|" and nxt == c:
                kind = c * 2
                i += 1
            else:
                kind = c
            out.append(Break(kind))
        elif (c == "," and brace == 0) or (c == "[" and not open_word) or (c == "]" and bracket == 0):
            flush()                    # a bound: an item of a list in code ends here
        else:
            if c in "{[":
                brace, bracket = brace + (c == "{"), bracket + (c == "[")
            elif c in "}]":
                brace, bracket = max(0, brace - (c == "}")), max(0, bracket - (c == "]"))
            buf.append(c)
            open_word = True
        i += 1
    flush()
    return out


def segments(ws: list[Word | Break]) -> tuple[list[Segment], bool]:
    """The simple commands, and whether the command's nesting cannot be read — a `)` with no opener, a
    backtick (a subshell in bash, an escape in PowerShell), a `case` — so no folder in it is known."""
    out: list[Segment] = []
    current: list[Word] = []
    before: list[str] = []
    depth, start_depth, odd = 0, 0, False
    for w in ws:
        if isinstance(w, Break):
            if current:
                out.append(Segment(current, before, w.kind, start_depth))
                current, before = [], []
            if w.kind in OPENS:
                depth += 1
            elif w.kind in CLOSES:
                odd = odd or depth == 0
                depth = max(0, depth - 1)
            elif w.kind == "`":
                odd = True
            before.append(w.kind)
        else:
            if not current:
                start_depth = depth
            odd = odd or (not w.quoted and w.text in ODD_WORDS)
            current.append(w)
    if current:
        out.append(Segment(current, before, None, start_depth))
    return out, odd


def base(text: str) -> str:
    name = re.split(r"[\\/]", text)[-1].lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


# The flags of a wrapper that take a value in the next word, so the value is not read as the program.
WRAPPER_VALUE_FLAGS = {"nice": ("-n",), "timeout": ("-k", "-s"), "sudo": ("-u", "-g", "-h", "-p"), "env": ("-u", "-C"),
                       "stdbuf": ("-i", "-o", "-e"), "xargs": ("-n", "-I", "-P", "-L", "-d", "-s")}


def program_at(cmd: list[Word]) -> tuple[int | None, bool]:
    """The index of the program of a simple command — past assignments and wrappers such as `timeout` —
    and whether an assignment or `env` stood in front of it."""
    i, prefixed = 0, False
    while i < len(cmd):
        w = cmd[i]
        if not w.quoted and ASSIGNMENT.match(w.text):
            i, prefixed = i + 1, True
            continue
        name = base(w.text)
        if name in WRAPPERS:
            prefixed = prefixed or name == "env"
            i += 1
            while i < len(cmd) and cmd[i].text.startswith("-"):
                i += 2 if cmd[i].text in WRAPPER_VALUE_FLAGS.get(name, ()) else 1
            if name == "timeout" and i < len(cmd) and DURATION.match(cmd[i].text):
                i += 1
            continue
        return i, prefixed
    return None, prefixed


def inline_code(cmd: list[Word], i: int) -> str | None:
    """The code a shell or an interpreter gets inline — `bash -c "…"`, `cmd /c …`, Python's `-c "…"` — or on its
    standard input from a here-document, when it reads its program there (`bash <<EOF`, `python - <<EOF`: no
    script and no file among its operands). A here-document fed to a script, or to any other program, is data."""
    name = base(cmd[i].text)
    if name not in SHELLS | INTERPRETERS:
        return None
    rest_words = [w for w in cmd[i + 1:] if not w.heredoc]
    for j, w in enumerate(rest_words):
        if w.text.lower() in INLINE:
            rest = rest_words[j + 1:]
            if not rest:
                return None
            if name == "cmd" and not rest[0].quoted:
                return " ".join(w.text for w in rest)
            return rest[0].text
    bodies = [w for w in cmd[i + 1:] if w.heredoc]
    if bodies and not any(not w.text.startswith("-") for w in rest_words):
        return bodies[0].text
    return None
