# sections — the heading tree of a Markdown file

A reader that needs a few sections of a long Markdown file takes the file's heading tree, picks the sections by their titles — or by their paths, where a title repeats under another heading — and reads only their line ranges — with the reading tool's offset and limit — instead of the whole file. The rule that says so, and what to do without this script, is in [`AGENTS.md`](../../FOUNDATION.md) → *Long Files* → *How to read a file — the defaults*; the standard every Markdown file is written to is in *Context Files & Data Storage Rules*, rule 7. This file says what the script does.

## What a section is

This script is the one home of the definition. A tool that cuts Markdown into sections — a search index, a vector store, a check of references to sections — imports the module or reads its output; it does not keep a definition of its own.

- **A heading** is an ATX heading: one to six `#`, then a space, a tab or the end of the line, at most three spaces of indentation — a tab counts four columns, so it makes the line indented code. The title is the rest of the line, without a closing run of `#` after a space or a tab: `## Log ##` is `Log`, `# C#` keeps its hash, `### ###` has no title.
- **A section** is a heading with everything down to the line before the next heading of the same or a higher level — its subsections included. **Without subsections** (`--own`) it ends before the next heading of any level.
- **The end of a section** skips trailing blank lines and separators: they carry nothing to read.
- **A path** is the titles of the headings above a section, from the top of the file, and its own, joined by `→`: `Report → Sales → Summary`. The heading above a section — its parent — is the nearest heading before it of a higher level. A title may repeat under different parents — `Summary` under `Sales` and under `Marketing` — and the path tells them apart; what has to be unique in a file is the path, so two headings with one parent need titles of their own.
- **Not headings:** lines inside a fenced code block, and the file's YAML front matter — `---` on the first line down to the next `---` or `...`. The front matter is neither a section nor text. A block opens on three or more backticks or tildes with at most three spaces of indentation — a backtick fence with no backtick after its run, so a sentence with inline code opens nothing — and closes only on a run of the same character, at least as long, with nothing after it; a block that never closes runs to the end of the file.
- **A separator** is a line of three or more dashes and nothing else. It splits a heading's own text into **parts** — stretches with no heading of their own. One part is just the heading's text; two or more are listed in the tree.
- Lines are numbered from 1, as the reading tool numbers them; a size counts the characters of the lines, line ends included.

## Commands

```bash
tools/py tools/sections/sections.py tree <file>            # every section: first-last line, chars, title
tools/py tools/sections/sections.py tree <file> --own      # the same, ranges without subsections
tools/py tools/sections/sections.py section <file> <name>…  # the range of the sections named — by title or by path
tools/py tools/sections/sections.py check <path>…          # the file or directory against the standard
tools/py tools/sections/sections.py check --summary .      # counts only, for the whole repository
```

**`tree`** prints a header line — the file, its lines, characters and headings — and one row per section: the range, the size and the title, indented by level. The front matter and text before the first heading come first when the file has them; parts follow their heading as `--- part 1`, `--- part 2`. The first line of a range is the reading tool's offset; the number of lines in it is the limit.

```
doctrine.md: 230 lines, 12345 chars, 14 headings
  1-5      54  (front matter)
  7-230 12200  # Doctrine
  9-60   3100    ## 8 rules the agent holds
 11-30   1000      ### 1. Revenue leads
```

**`section`** finds a section by its title and prints `lines 9-60 (offset 9, limit 52), 3100 chars: ## 8 rules the agent holds`. A name and a title are compared without case, diacritics, `` ` ``, `*`, `_`, and with single spaces; `#` at the start of the name is dropped, so a row pasted from the tree works, and so do quotes around the whole name. The steps, the first step with a hit deciding: the same title; the same title without the numbering it opens with (`Revenue leads` for `1. Revenue leads`); a title the name opens, at a word's end (a space, `(`, `:` or `,` follows); a name ending in `...` or `…` matches every title that opens with what stands before it.

A name may also be a **path**: titles joined by `→` — `"Sales → Summary"`, quoted as one argument. Each title is matched the way a single name is, inside the section the title before it landed on and anywhere below it, so a path may leave out the headings above its first title and those between its titles; a path pasted from a reference in the rules (`→ *Long Files* → *How to read a file — the defaults*`, an opening arrow and the italics included) works as written. The separator is the arrow because the rules already write a section inside a section with it, and because the shell gives it no meaning — `>` left unquoted would redirect the output into a file named after the section. A title that holds an arrow itself is still found, as a whole name and inside a path: the arrows of a name are tried both as joints and as part of a title. No title runs on past an ellipsis, so `Pricing… → Summary` is two titles.

Exactly one heading is a hit. Several that fit leave one exception: the heading whose **whole path** the name spells out — from the top of the file, every title in full — is picked, since that path is the section's address and `check` keeps it unique. Otherwise none, or several, ends with exit 1 and a message; several are listed by their whole paths with their line ranges, and each of those paths, given back, picks its section. The script never picks one by guessing.

**`check`** reports, per file, with the line and the fix:

| Code | What it means |
|---|---|
| `no-heading` | the file has content and no heading at all |
| `text-before-heading` | content between the front matter (or the top of the file) and the first heading — it belongs to no section |
| `duplicate-title` | a title already used under the same parent, compared the way `section` compares — the two sections then share one path, and a section is picked by its path, so neither can be picked. A title repeated under different parents is no finding |
| `heading-without-title` | a heading with nothing after the `#` |
| `underline-heading` | `---` or `===` right under a line of a paragraph: Markdown makes that paragraph a heading the tree does not know. A block that opens with a list item, a quote, a table row, HTML or an indented line is not a paragraph here, because Markdown does not underline it either |

A directory is read as the Markdown files the repository does not ignore (`git ls-files --cached --others --exclude-standard`); outside a repository, as every `.md` file under it, hidden directories skipped. Not checked: whether new content that fits under no heading got one of its own — that takes reading the content — and a skipped heading level (`#`, then `###`), under which the definition works unchanged.

## Exit codes

`tree` and `section`: 0; `section` 1 when a name matches no heading or several; 2 when the file is missing or is not UTF-8. `check`: 0 with no findings, 1 with findings, 2 when a path is missing or a file is not UTF-8. Nothing is ever written.

## As a module

```python
# sections: this file as a module, loaded by its path (below)
doc = sections.read("doctrine.md")   # or sections.parse(text)
for s in doc.sections:
    s.level, s.title, s.line, s.end, s.own_end, s.chars, s.parts
hits = sections.find(doc, "Revenue leads")        # a title, or a path:
hits = sections.find(doc, "Doctrine → Revenue leads")
sections.parents(doc)                # per heading line, its parent section, None at the top
sections.path_text(doc, hits[0])     # "Doctrine → 8 rules the agent holds → 1. Revenue leads"
findings = sections.check(doc)       # [Finding(line, code, message)]

# the parser, line by line — lines without their line ends
sections.atx_heading("## Log ##")    # (2, "Log"); None when the line is no heading
sections.fence_run("~~~~ yaml")      # ("~", 4, "yaml"); None when the line is no fence
sections.closes_fence("~~~~", ("~", 4))   # True
sections.fenced_lines(lines)         # per line: inside a fenced block, fences included
```

The module is the tools' one Markdown parser: a tool that reads Markdown calls these functions instead of keeping its own, and a tool outside this folder loads the file by its path with `importlib` and stops loudly when it will not load — how, and why no other script of the tools is imported: [`../README.md`](../README.md) → *What the template exports as a library*. Importing it reads no file and runs nothing.

## Why a script on demand

It answers or returns an error code — there is no server that might not be up, no state between calls, and the standard library only, so it runs from any shell on either station. A role without a shell of its own reads whole files until a guard in the repository's hooks lets it run this one command.

## Tests

```bash
tools/py -m unittest tools/sections/test_sections.py
```

Made-up files in temporary directories; the directory test runs `git init` in one. The parser's five CommonMark rules — a fence's run length, its character, a backtick in a backtick fence's info string, a heading's indentation and level, the closing run of `#` — are tested on the functions themselves, and so is loading the module by its path without a process, a walk of the tree or a look for the repository's root.

## Drzewo sekcji w tym repozytorium

Przeniesione z części firmowej reguł (`company/RULES.md`, sekcja *Session Hygiene (`/lint`, `/sa-close-session`)*, pierwszy etap budżetu rdzenia): w pliku wczytywanym zawsze zostaje skrót, a pełna treść leży tutaj.

Skrypt drzewa nagłówków Markdown — drzewo sekcji pliku z zakresami linii, sekcja po nazwie i sprawdzenie pliku wobec standardu sekcji; regułę czytania z drzewem niesie rdzeń (`FOUNDATION.md` → *Long Files* → *How to read a file — the defaults*) — leży w [`tools/sections/`](README.md) i nie potrzebuje naszej konfiguracji. Polecenie z rdzenia, `tools/py tools/sections/sections.py tree <file>`, działa tu bez zmian.
