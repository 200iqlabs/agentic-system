---
description: "Rule files and sections the skill sa-sync-git refers to; read when a step refers to a rule by name."
updated: 2026-11-22
review: when the procedure of the skill sa-sync-git or a tool these steps refer to changes
---

# sa-sync-git — references

Part of the skill [`sa-sync-git`](SKILL.md): the full text of the steps that `SKILL.md` summarises. It binds just as `SKILL.md` does; you read it in full before you carry out a step.

## Contents

- References

## References

- Commit scopes, the rule of one commit per scope: `FOUNDATION.md` → *Commit Convention*; scopes shared with the template: [`tools/commit-scopes.md`](../../tools/commit-scopes.md)
- The task model, the identifier as a promise, the channel to other repos: `FOUNDATION.md` → *Task Registry*
- The registry contract (fields, enums, directories): [`tools/tasks/schema.yaml`](../../tools/tasks/schema.yaml)
- The state board and the legend: `FOUNDATION.md` → *Status Protocol*
- Scope of a correction: `FOUNDATION.md` → *The scope of a correction is the scope the user named*
- Parallel sessions in the repo: the company part of the rules (`company/RULES.md`), if you have it; a commit only with paths — the hook `tools/hooks/commit-paths.sh`
- The tools of this exchange: [`tools/sync-git/README.md`](../../tools/sync-git/README.md)
- Number counters (registers, forms of references) and paths excluded from rewriting: [`tools/sync-git/config.yaml`](../../tools/sync-git/config.yaml)
- Linter: [`.claude/commands/lint.md`](../../.claude/commands/lint.md)
- Closing in substance: [`skills/sa-close-session/SKILL.md`](../../skills/sa-close-session/SKILL.md)
