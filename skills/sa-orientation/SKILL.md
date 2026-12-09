---
name: sa-orientation
description: "Restates where the session stands in one short reply: the work, what for, what is done and verified, what it needs from the person. Use when the person is lost or back from a break: \"where are we\", \"I lost the thread\"."
metadata:
  contract: "1"
  area: user-guidance
  gates: "none"
---

# Orientation

One short reply that gives the person the thread of the session back. Two situations call for it: they did not follow the previous reply, or they return after a break and no longer remember where things stood. What matters most: this is a **summary of the state, not a replay of the road to it** — and it starts no new work.

## Invocation

```
/sa-orientation [scope]
```

The scope narrows the reply to one thread of the session — a task, a file, a topic. Without it, the reply covers the thread the session is working on now. Write the reply in the person's language — the one they write to you in, not the language of this file.

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs went wrong (paths in the template's layout; a repository that keeps the foundation elsewhere says where in its rules):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-orientation
```

2. Nothing else by default. The source is the session itself. When the session runs a process that keeps its state in a file — an onboarding run — read that file's current state instead of reconstructing it from the conversation: the file is what survived, the conversation is what you remember of it.

## Steps

1. **Settle the thread.** The one in progress, or the one the scope names. A session that carries several threads gets the four parts for that one thread, and one closing line that names the others — no state for them.
2. **Sort the state into three kinds before you write**: done and verified; done and not verified; planned. A step that ran and whose result nobody checked is *not verified* — never *done*. This is the moment an optimistic summary costs an hour later.
3. **Count what waits for the person** — decisions (they have to choose) and actions (they have to do something). Count them; do not write them out.
4. **Write the reply** in the shape of *Output contract*, and stop.
5. **Then what waits.** When the count is above zero, name the first item and ask about it — decisions first, because an action resting on an unsettled choice often stops being needed.

Length follows the **state of the work**, not the number of steps that led to it: after three hours and forty tool calls the reply may be five lines, and usually should be. A technical detail enters only when it changes what the person does next.

If the person did not follow the previous reply, saying it again in other words does not help — step back and say what the work is and what it is for.

## Output contract

A message for the person: four parts, always in this order, each short, under the same four labels translated into the person's language.

```
**Where we are:** <what the session is working on — one line>
**What for:** <what it gives in practice — one line>
**State:** <what is done and verified · what is done and not verified · what is planned — and any part of the scope that was skipped, with the reason>
**From you:** <what is needed from the person — or, plainly, nothing, and what happens next>
```

- *From you* is never left empty. With nothing needed, it says so and names the next step — silence there reads as a hidden expectation and stops the work for no reason.
- With decisions or actions waiting, *From you* gives their **number** and says they follow one at a time (step 5). It does not list them.
- May not appear: a list of tool calls, a retelling of the conversation, a list of pending items, the start of new work.

No script checks a reply in a conversation. The person reading it does, against the four labels and the three bullets above.

## Gates

This skill only reads: it changes no file, performs no irreversible act and sends nothing anywhere. Its header carries `gates: "none"`.

## Edge cases

**Handled**

- *Nothing has been established in the session yet.* Say so in one sentence and ask what the person wants to work on; do not fill the four parts with guesses.
- *The session resumed after compaction, or from a handover.* State what the summary or the handover says, and mark as *not verified* everything you have not checked against the files since.
- *A part of the scope was skipped.* Name it under *State* with the reason — an omission the person does not hear about comes back as a surprise at the end.
- *The person asks again right after an orientation.* They need something else than a third summary: ask which of the four parts is unclear.

**Deliberately not handled**

- *The state of an entity — a project, a customer, a department.* That is its state board, read in full; this skill restates a session, and a session's view of an entity is not its state.
- *A handover for the next chat.* A handover is written for an agent that lacks this conversation and carries what an orientation leaves out on purpose; write it in your answer for the person to paste into the new chat (Basic has no handover command), or point to the state file of the process.

**Unresolved — stop and ask**

- The scope names a thread this session has not worked on — ask whether they mean another chat, and do not reconstruct it from the repository.
- You cannot tell whether a step was verified — ask, or check it now and say which you did.

A case that is on none of these lists is unresolved: stop and ask. Carrying on is not an option this skill has.

## After the run

This skill keeps a lesson bank, `lessons/sa-orientation.yaml` at the repository root — a foundation skill's bank lies outside its folder, whose files every update from the template overwrites. Record a case there when the person rejected the reply, corrected it, or asked for the same orientation again because the first one did not help; when the reply called something done that turned out unverified; or when a better shape was found:

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-orientation --signal <signal> \
  --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the `sa-skill-creator` skill and decided by a person — never edited into this file by the agent that ran it.
