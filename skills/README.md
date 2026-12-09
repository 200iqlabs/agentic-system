# skills/ — the foundation's skills

A skill is a folder with a `SKILL.md` that tells the agent how to do one kind of work. Skills live in three layers, and this folder is the first of them.

| Layer | Folder | Prefix | Who changes it |
|---|---|---|---|
| foundation | `skills/<name>/` (here) | `sa-` | `/update-tools` replaces these folders with each new version — never edit them for your own content |
| company | `company/skills/<prefix>-<name>/` | the prefix in `company/company.yaml` | your company |
| department | `departments/<DEPARTMENT>/skills/<prefix>-<name>/` | the prefix in the department's `box.yaml` | that department |

## Where a new skill goes

- It works on the content of one department — that department's `skills/`.
- It is work of the whole company that no department runs — `company/skills/`.
- Never in this folder: an update would overwrite it. The skill `sa-skill-creator` asks which layer and builds the skill under the skill contract (`skills/sa-skill-creator/contract.md`).

To change *what* a foundation skill knows about your company — not *how* it works — write an extension file instead of editing the skill: `company/extensions/<skill-name>.md` for the whole company, `<department>/extensions/<skill-name>.md` for one department. The skill reads them before it runs (rules core, *Foundation Skills and Company Content*).

## Linking skills where the agent looks for them

A harness looks for skills in one flat folder of its own (`.claude/skills/` for Claude Code, and the equivalents of other tools). Nothing reaches the agent until it is linked there:

```bash
tools/sync-skills.sh        # links every layer at once; the links stay out of git
```

Run it after cloning, and after adding, moving or removing a skill or a department. How it works: `tools/skill-links/README.md`. The validator: `tools/py skills/sa-skill-creator/scripts/validate.py`.

## Lessons

Every skill keeps what its overruled runs taught it in a lesson bank — for the foundation's skills, `lessons/<skill-name>.yaml` at the repository root, so an update of the skill never erases them. A bank is written only through `skills/sa-skill-creator/scripts/lesson_bank.py` (rules core, *Every Skill Has a Lesson Bank*).
