"""code_paths — paths into the knowledge base written in the code of scripts.

The second source of edges in the link graph. A Markdown link is read back by relink; a
path written into a script — `open("context/finances/rules.yaml")`, `ROOT / "context" /
"tasks"`, `Join-Path $RepoRoot 'context\\tasks'` — was read back by nothing. It is a
dependency all the same, and a stronger one: a dead link misleads a reader, a dead path in
code stops the tool. This module owns the definition of such a path, the way relink owns
the definition of a link, so the graph and the linter that asks it cannot disagree.

What it does not decide: where a path resolves, whether it exists, and which directories
count as the knowledge base. Those depend on other files and on configuration, which
change without changing the script — so they are the graph's to settle on every run,
while what is extracted here depends on the script's text alone and can be cached against
its hash.

Deliberately heuristic, and deliberately narrow:

- **Only literals.** A Python string constant, a string the shell, PowerShell or a
  JavaScript module would see, or a path spelled from constant parts (`a / "b" / "c"`,
  `os.path.join(x, "b", "c")`, `Path("b", "c")`). A path computed at run time is not
  visible to reading, and pretending otherwise would invent edges.
- **Comments are masked, and so are docstrings.** Both describe the code; neither is
  something the code opens. A stale path in prose is a documentation problem, and the
  Markdown link graph is where documentation is checked.
- **Templates are not paths.** A literal that runs into a placeholder — an f-string field,
  `%s`, `{}`, `$Month`, a `+` concatenation, a glob character — is the prefix of a path the
  code builds, not a path; reading `state/pool-review/_review-` as a file would report a dead
  path that was never meant to exist.
- **Tests are not sources.** A fixture builds a synthetic tree in a temporary directory,
  so the paths in it describe that tree, not this repository. Measured on the repository
  this landed in: 368 candidates came from test files, and almost all of them named files
  that exist nowhere.
- **A line can say it names no file.** `context-graph: ignore` anywhere on the line — in a
  comment, where the masking cannot eat it because the marker is read from the raw line —
  takes every path on it out of the graph. It is the honest way out for a literal that
  only looks like a path (a prefix a script matches old transcripts against, say), and it
  leaves a trace in the code instead of a silent exception in a config.
"""
from __future__ import annotations

import ast
import os
import re

# Extensions read as code. Anything else is not scanned for paths.
CODE_EXTENSIONS = (".py", ".sh", ".mjs", ".ps1")
IGNORE_MARKER = "context-graph: ignore"

# Characters a path is made of. `\w` is Unicode, so non-ASCII directory names survive.
_RUN = re.compile(r"[\w.\-/+@]+")
# Right after a run: the code is still building the path — a placeholder, a glob, a
# variable, or the sentinel standing in for an f-string field or a `+` operand.
_CONTINUES = set("{}$%<*?[\x00")
# How many space-separated words a path may carry. A directory name with a space in it is
# rare but real; each word is one more reading to try, and the graph keeps the first that
# exists — the same readings-in-order idea relink uses for a link.
_MAX_SPACED_WORDS = 3
_SENTINEL = "\x00"


def is_code(rel: str) -> bool:
    return rel.endswith(CODE_EXTENSIONS)


def is_test(rel: str) -> bool:
    """A test file: its paths describe a fixture tree, not this repository."""
    parts = rel.split("/")
    name = parts[-1]
    stem = name.rsplit(".", 1)[0]
    if any(p in ("tests", "test", "__tests__") for p in parts[:-1]):
        return True
    return (stem.startswith("test_") or stem.endswith("_test") or name == "conftest.py"
            or stem.endswith((".test", ".spec", ".Tests")))


# --- candidate readings of one run of text ---------------------------------------

def _root_of(token: str, roots: tuple[str, ...]) -> bool:
    """Below a root, never the root itself.

    The bare name of a root is not a dependency on anything a move could break — every
    script in the repository runs inside it — and as a word it is common prose: measured,
    `context` alone matched status-line text and error messages in eleven places.
    """
    return any(token.startswith(r + "/") and len(token) > len(r) + 1 for r in roots)


def _clean(token: str) -> str:
    token = token.replace("\\", "/")
    while token.startswith("./"):
        token = token[2:]
    return token.rstrip(".,").rstrip("/")


def _candidates(text: str, roots: tuple[str, ...]):
    """Yield (offset, readings) for every path into the roots found in one string.

    `readings` is the path as written up to the first space, followed by the same path
    extended over each of the next few space-separated words — tried in that order by the
    graph, which keeps the first that exists.
    """
    for m in _RUN.finditer(text):
        start, end = m.span()
        run = m.group(0)
        before = text[start - 1] if start else ""
        if before == "$":
            # `$PWD/context/x`, `$RepoRoot/context/x`: the first segment is the variable
            # naming the repository root, not part of the path.
            if "/" not in run:
                continue
            run = run.split("/", 1)[1]
        elif run.startswith("/"):
            # `${ROOT}/context/x`, `"$ROOT"/context/x`, `$(git ...)/context/x` and an
            # f-string field followed by `/`: a root spelled at run time, then the path.
            closes = before in ('"', "'") and start >= 2 and text[start - 2] not in " \t=(,["
            if not (before in ("}", ")", _SENTINEL) or closes):
                continue          # an absolute path: not inside the repository
            run = run.lstrip("/")
        elif before and (before.isalnum() or before in "_.-/+@\\"):
            continue              # the middle of a longer word
        if end < len(text) and text[end] in _CONTINUES:
            continue              # the prefix of a path being built
        if not _root_of(_clean(run), roots):
            continue
        readings = [_clean(run)]
        extended = run
        # The following words, one at a time, each separated by exactly one space.
        pos = end
        for _ in range(_MAX_SPACED_WORDS):
            nxt = _RUN.match(text, pos + 1) if text[pos:pos + 1] == " " else None
            if nxt is None:
                break
            if nxt.end() < len(text) and text[nxt.end()] in _CONTINUES:
                break
            extended = extended + " " + nxt.group(0)
            readings.append(_clean(extended))
            pos = nxt.end()
        yield start, readings


# --- masking comments ------------------------------------------------------------

def _blank(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def _mask_hash_comments(text: str) -> str:
    """`#` opening a word, outside quotes, to the end of the line — shell and PowerShell."""
    out_lines = []
    for line in text.split("\n"):
        quote, kept = None, []
        for i, ch in enumerate(line):
            if quote:
                kept.append(ch)
                if ch == quote and (i == 0 or line[i - 1] != "\\"):
                    quote = None
            elif ch in "'\"":
                quote = ch
                kept.append(ch)
            elif ch == "#" and (i == 0 or line[i - 1] in " \t;"):
                break
            else:
                kept.append(ch)
        out_lines.append("".join(kept))
    return "\n".join(out_lines)


def _mask_js_comments(text: str) -> str:
    """`/* ... */` blocks and `//` to the end of the line, outside quotes."""
    out, i, n, quote = [], 0, len(text), None
    while i < n:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"`":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if text.startswith("/*", i):
            close = text.find("*/", i + 2)
            close = n if close < 0 else close + 2
            out.append(re.sub(r"[^\n]", " ", text[i:close]))
            i = close
            continue
        if text.startswith("//", i) and (i == 0 or text[i - 1] != ":"):
            close = text.find("\n", i)
            close = n if close < 0 else close
            out.append(" " * (close - i))
            i = close
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _text_refs(text: str, ext: str, roots: tuple[str, ...]):
    if ext == ".ps1":
        text = re.sub(r"<#[\s\S]*?#>", _blank, text)
        text = _mask_hash_comments(text).replace("\\", "/")
    elif ext == ".sh" or ext == ".py":
        text = _mask_hash_comments(text)
    else:
        text = _mask_js_comments(text)
    for no, line in enumerate(text.split("\n"), 1):
        for _offset, readings in _candidates(line, roots):
            yield no, readings


# --- Python ----------------------------------------------------------------------

def _const(node) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _python_refs(text: str, roots: tuple[str, ...]):
    tree = ast.parse(text)
    skip: set[int] = set()          # constants read as part of something larger, or prose
    strings: list[tuple[int, str]] = []
    constants = []

    for node in ast.walk(tree):
        if _const(node) is not None:
            constants.append(node)
        # Docstrings and bare string statements describe the code; nothing opens them.
        body = getattr(node, "body", None)
        if isinstance(body, list):
            for stmt in body:
                if isinstance(stmt, ast.Expr) and _const(stmt.value) is not None:
                    skip.add(id(stmt.value))
        # An f-string: its constant parts are read together, a field as the sentinel.
        if isinstance(node, ast.JoinedStr):
            spelled = []
            for value in node.values:
                skip.add(id(value))
                part = _const(value)
                spelled.append(part if part is not None else _SENTINEL)
            strings.append((node.lineno, "".join(spelled)))
        # `a / "b" / "c"` — a path spelled from constant parts.
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            parts, cur = [], node
            while (isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.Div)
                   and _const(cur.right) is not None):
                parts.append(cur.right)
                cur = cur.left
            if _const(cur) is not None:
                parts.append(cur)
            elif (isinstance(cur, ast.Call) and cur.args
                  and all(_const(a) is not None for a in cur.args)
                  and (getattr(cur.func, "id", None) or getattr(cur.func, "attr", ""))
                  in ("Path", "PurePath", "PosixPath", "WindowsPath")):
                # `Path("context") / "company" / "people.yaml"` — the chain starts inside a
                # constructor. Measured: the people registry is located exactly this way,
                # and without this the graph missed the module that loads it.
                parts.extend(reversed(cur.args))
            if len(parts) >= 2 and id(parts[0]) not in skip:
                parts.reverse()
                skip.update(id(p) for p in parts)
                strings.append((node.lineno, "/".join(_const(p) for p in parts)))
        # `os.path.join(x, "b", "c")`, `Path("b", "c")` — the constant tail is the path.
        if isinstance(node, ast.Call) and node.args:
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in ("join", "Path", "PurePath", "PosixPath", "WindowsPath"):
                tail = []
                for arg in reversed(node.args):
                    if _const(arg) is None:
                        break
                    tail.append(arg)
                if len(tail) >= 2:
                    tail.reverse()
                    skip.update(id(a) for a in tail)
                    strings.append((node.lineno, "/".join(_const(a) for a in tail)))
        # `"state/pool-review/_review-" + month`: the constant is the prefix of a path the
        # code builds, so it is read as running into a placeholder.
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = _const(node.left), _const(node.right)
            if left is not None:
                skip.add(id(node.left))
                strings.append((node.left.lineno, left + _SENTINEL))
            if right is not None:
                skip.add(id(node.right))
                strings.append((node.right.lineno, _SENTINEL + right))

    for node in constants:
        if id(node) not in skip:
            strings.append((node.lineno, node.value))

    for lineno, value in strings:
        for offset, readings in _candidates(value, roots):
            if _is_whole(value, readings):
                yield lineno + value.count("\n", 0, offset), readings


def _is_whole(value: str, readings: list[str]) -> bool:
    """Whether a Python literal IS the path, rather than prose that mentions one.

    The syntax tree gives a literal's boundaries, so in Python this is checkable, and it is
    the line between what the code opens and what it prints: an error message naming the
    file to fix, a prompt, a regular expression matched against old transcripts. Measured
    on the repository this landed in, 46 of 139 Python candidates were such prose, and the
    one that did not resolve was a sentence recording where a file used to live. In the
    other languages the word is the unit the language gives, and a word that is a path is
    a path.
    """
    text = value.strip()
    if text.startswith(_SENTINEL):
        text = text.lstrip(_SENTINEL).lstrip("/")
    return _clean(text) in readings


# --- the one entry point -----------------------------------------------------------

def extract(text: str, rel: str, roots) -> list:
    """Every path into `roots` written in the code of one file, as `[line, readings]`.

    `roots` are the top-level directories of the knowledge base, repository-relative.
    A file whose Python does not parse is read as text, with `#` comments masked: some
    coverage beats none, and a script that does not parse has a louder problem already.
    """
    roots = tuple(sorted({r.strip("/") for r in roots if r and r.strip("/")}))
    # Every path into a root spells the root's name somewhere in the file, whether as one
    # literal or as the first of several parts — so a file that never does has none, and
    # is not parsed. Most code in a repository never names the knowledge base at all.
    if not roots or not any(r in text for r in roots):
        return []
    ext = os.path.splitext(rel)[1]
    if ext == ".py":
        try:
            found = list(_python_refs(text, roots))
        except (SyntaxError, ValueError):
            found = list(_text_refs(text, ".py", roots))
    else:
        found = list(_text_refs(text, ext, roots))
    raw = text.split("\n")
    out, seen = [], set()
    for line, readings in found:
        if 0 < line <= len(raw) and IGNORE_MARKER in raw[line - 1]:
            continue
        # Hidden entries are where tooling keeps its state (`.graph`, `.env`), not
        # knowledge — the same line the graph's walk draws for nodes.
        if any(seg.startswith(".") for seg in readings[0].split("/")):
            continue
        key = (line, readings[0])
        if key in seen:
            continue
        seen.add(key)
        out.append([line, readings])
    out.sort(key=lambda item: (item[0], item[1][0]))
    return out
