# tools/scheduler — the main working tree

This version starts nothing on a timer: every piece of work begins in a conversation with a person. The folder keeps one script that other tools need.

## `checkout.py`

Conversations in this repository often work in a git worktree (`.claude/worktrees/<name>`), which is deleted when its work is merged. A tool that keeps something for the whole station — the store of raw material taken in by `tools/inbox/`, for one — must point at the main working tree, never at a worktree that disappears a day later.

The answer comes from git itself: every worktree shares the main tree's git directory (`git rev-parse --git-common-dir`), and the main tree is that directory's parent. A copy of the repository that is not a git checkout has no other tree, so the path given is its own answer.

```bash
tools/py tools/scheduler/checkout.py .        # prints the main working tree of the repository the path lies in
```

Other tools load it by path (`main_checkout(path)`), so it has no dependencies beyond the standard library and git.

## What is not here

Work that runs on a schedule with no person present is part of Pro.
