---
description: The procedure that keeps the person's calendar in line with the tasks' reminders, for a deployment whose task contract names a reminders tool (`instance_tools.reminders`) — run after every change of a task with reminders, and by the close ritual for the tasks changed and archived since the last close
updated: 2026-12-05
review: when the reminders tool's interface (tools/tasks/SPEC.md → Instance tools) changes
---
# Reminders — the calendar in line with the tasks

[`SKILL.md`](SKILL.md) → *Reminders* sends you here. The tool belongs to the deployment and lies where the task contract's `instance_tools.reminders` says; its interface — the modes, the JSON it prints — is fixed by the foundation (`tools/tasks/SPEC.md` → *Instance tools*). The tool says what the calendar should hold; the calendar connector says what it holds; this procedure brings the second in line with the first. No such key in the contract → none of this runs, and the skill does not mention it.

## When

After every mode that changed a task file of a task with reminders — *New task*, *State change*, *Pick up*, *Hand to a person*, a pool-review batch — once the change is committed. The close ritual runs the same matching for the tasks changed and archived since the last close (`sa-close-session` → *Step 4a*).

## Steps

1. **Ask the tool:** `tools/py <reminders tool> --id <id>…` for the tasks just changed. Each task in its output carries `live` (is the task still in the registry), `marker` (`[<id>]`), `search` (what to look the events up by), `events[]` (what the calendar should hold, with the event's arguments) and `previous[]` (start minutes the task's reminders had before). Exit 1 — show its `errors` to the person and go on only with the tasks given without one.
2. **Read the calendar** with the calendar connector: the events found by `search` whose title ends with the marker. Without a calendar connector in this session — change nothing, and give the person the tool's command with the list of actions below (each with title and time), so they can carry them out where they have the calendar.
3. **Match by the start minute**, one event at a time:

   | The tool says | The calendar holds | Do |
   |---|---|---|
   | an event at this minute | an equal event | nothing |
   | an event at this minute | one with another title or description | update it |
   | an event at this minute | nothing marked | create it — but first look at that minute for an event **without** the marker: if one stands there, ask the person and create nothing |
   | no event at this minute, and the task is not `live` or the minute is in `previous[]` | a marked event | remove it |
   | no event at this minute, and the minute is not in `previous[]` | a marked event | ask the person — nobody knows where it came from |

4. **Remove only** the events of the tasks changed in this session, and — from the close ritual — of the tasks archived since the last close in its scope. Removing any other event is a question.
5. **Say what changed** in one line per task: created, updated, removed, and the questions waiting.

## Consent

A change the person accepted for a task covers its calendar consequences: no separate question is asked for them. Every anomaly — an unmarked event in the way, a marked event at a minute the task never had, two events for one minute — is a question, and nothing is changed until the person answers.
