# The company's agent system

The main rules file of this repository. Every agent tool reads it; Claude Code through `CLAUDE.md`, which has one line, `@AGENTS.md`. It is short on purpose: it says where the rules are and how to load them. The file belongs to the company, which extends it with rules of its own.

## Three parts of the rules — all bind at once

| Part | Where | What it carries |
|---|---|---|
| **The foundation core** | [`FOUNDATION.md`](FOUNDATION.md) | the rules of working with this knowledge base; it imports [`IDENTITY.md`](IDENTITY.md) itself |
| **The company part** | [`company/RULES.md`](company/RULES.md) | everything that belongs to the company |
| **Rule stores** | `rules.yaml` at the root, in `company/` and in entities | rules written down from decisions and from the operator's corrections |

## Loading the core and the company part

**Claude Code** expands the two lines below when the session starts — the content of both files is already in context, so you do not read it again:

@FOUNDATION.md
@company/RULES.md

**Another tool** does not expand these lines; some load both files through the always-on files that `tools/rules/autoload.py` writes ([description](tools/rules/README.md)). **You do not have the content of both files** — before you do anything else, read them in full, `FOUNDATION.md` first, then `company/RULES.md`, in consecutive slices when the tool cuts a read short, and apply them as if they stood here. The content of the two files is never pasted into a tool's rules files: a copy drifts from the original.

## Rule stores

Rules from decisions and the operator's corrections lie in `rules.yaml`, record by record: [`tools/rules/README.md`](tools/rules/README.md). The foundation's store (`rules.yaml` at the root) and the company's (`company/rules.yaml`) bind in every session: Claude Code gets their short views from the session-start hooks; another tool runs `tools/py tools/rules/view.py --home foundation`, then `tools/py tools/rules/view.py --home company`, before its first answer.
