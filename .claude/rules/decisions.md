---
paths:
  - "**/decisions/**"
---
# Decisions — the full rules

Moved here from the rules core (`FOUNDATION.md` → *Decisions*, first stage of the core's budget): the core keeps the rule in short form; this file arrives with a read of a file in a `decisions/` folder. A new decision is written with the `new` command of the decisions tool (`tools/decisions/README.md`).

## Decisions

A **decision** is something settled that later work has to follow: the system boundary,
which module owns what, why a format or a tool was chosen. It lives as **one file per
decision** in the entity's `decisions/` folder — or in `registry/decisions/` when it
belongs to no single entity.

```yaml
---
title: "Payroll stays outside the system"   # always quoted
status: accepted        # proposed | accepted | superseded | withdrawn
date: 2026-09-20        # when it was settled
superseded_by:          # required when status: superseded — the file name that replaced it
withdrawn_on:           # required when status: withdrawn — the day it stopped holding
---
```

Then free-form Markdown — a good default is **Context** (what forced the choice),
**Decision** (what was settled, stated so it can be followed), **Consequences** (what
code and people now do differently). Write it for a reader who was not in the room: the
reader is usually an agent in another repository.

**A decision is changed by a new decision, not by an edit.** When a choice is reversed,
write the new file and set the old one to `superseded` with `superseded_by` — the history
of *why it used to be different* is exactly what somebody asks about a year later. Typos
and clarifications are ordinary edits.

**A decision nothing replaced is withdrawn, not superseded.** When a decision stops holding and no decision takes its place — practice went the other way, its subject is gone — set it to `withdrawn` with `withdrawn_on`, the day it stopped holding, and say in its text why it no longer holds and who withdrew it. Left `accepted` with a note in its text, it shows as binding wherever only the header is read; a new decision written only so the old one has something to point at would pretend somebody settled something new. A choice somebody did reverse is still a new decision, and the old one is `superseded`.

**An open decision is carried by a task, and carrying is a link.** A `proposed` decision waits for somebody to decide it, so a live task takes it there — and says so with a link: the task links to the decision's file, or the decision links to the task (`[REPO-142](…)`, or a link to the task's file). An id or a file name written in prose carries nothing, so a note or a report that only mentions a decision does not hide it. A link is what a script reads without judgement, so a check can find the open decision no task carries and name it to whoever has to decide.

`decisions/` is referenced as a folder in `catalog.md`, not file by file (it is in
`catalog_exclude_dirs`): the folder is its own list.

*Exception path:* unsure whether an edit reverses a decision or only clarifies it — ask
whether anything done under the old text would now be done differently; if so, or if you
cannot tell, write a new decision. Unsure whether a decision that no longer holds was replaced or withdrawn — ask whether some decision now says what to do instead: if one does, `superseded` by it; if none does, `withdrawn`. Unsure whether a task carries a decision or only mentions it — ask whether somebody is to settle it in that task: if so, a link; if not, prose.
