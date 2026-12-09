---
paths:
  - "**/data/**/*.md"
  - "**/deliverables/**/*.md"
---
# Trust — the full rules

Moved here from the rules core (`FOUNDATION.md` → *Trust*, first stage of the core's budget): the core keeps the rule in short form; this file arrives with a read of a file in a `data/` or `deliverables/` folder — the files that carry settled facts and so the `verified` field. The command that records a confirmation: `/potwierdzam`.

## Trust — a settled fact and an agent's claim look identical

Nothing in a file says where its contents came from. A fact the user settled and a claim
an agent inferred read exactly the same: a sentence in `data/`, a row in `status.md`, a
paragraph in a deliverable. The reader — a person, or the next agent — gets both in the
same declarative voice, and the next agent quoting the inferred one promotes it to a
settled fact. Left alone, that mechanism only compounds: the longer the base lives, the
more of it rests on claims nobody ever checked, and the harder it is to tell which.

Patching it afterwards does not scale. A warning written against the one claim that went
wrong protects against that claim and no other; the next one arrives with no warning
attached to it, because nobody knew to write one.

### The field

A file carrying settled facts MAY declare who confirmed them:

```yaml
verified:
  - by: human:alice
    at: 2026-03-04T11:20:00+01:00
```

`by` names the actor **and its kind**: `human:<id>` for a person, `process:<id>` for an
automated process, `<vendor>/<version>` for a tool or an agent. `at` is ISO 8601 with an
explicit UTC offset. A single entry may be written as a bare mapping with no list dash;
read it as a one-item list.

**No field means unconfirmed, and unconfirmed is the ordinary default** — not a gap
somebody owes you. Which files are in scope at all, and which directories are excluded,
live in the linter's config; they are repository data and are not restated here.

### Three levels, derived and never written down

| What `verified` holds | Level |
|---|---|
| no field, or a field holding no entries at all | unconfirmed |
| one or more entries, none of them from a `human:` actor | machine-confirmed |
| at least one `human:<id>` entry | reviewed by a person |

**A level is earned by an entry, never by the field.** An empty list (`verified: []`) is
unconfirmed, exactly as an absent field is: read as "no entry carries a `human:` prefix"
it would satisfy the middle row without a single confirmation behind it, and a level that
can be reached by writing nothing measures nothing.

The level never gets a field of its own. A second field drifts from the list it is derived
from, which is the same "one fact, one home" that governs everything else here.

**Reviewed by a person does not mean true.** The field records that somebody looked, and
nothing beyond that: not that the content is correct, not that it is still current, not
that the reviewer agreed with it. Read as a verdict on the content it would be worse than
no field at all, because it would lend an unexamined claim the authority of a review it
never received.

*Exception path:* an entry whose actor has no recognisable kind — `by: alice` with no
prefix, a `human:` entry with no `at` — confirms nothing: read the file at the level its
well-formed entries give, and say which entry you discounted.

### An agent never awards itself a human confirmation

**A `human:` entry is written only for a confirmation the person gave, and only by the confirmation tool.** The person gives it one of two ways: by invoking the confirmation command against a named file, or by confirming a named file directly and unambiguously in their own chat message. Nothing else is a confirmation, and the list below has no exceptions:

- not on the agent's own initiative, and not because a file looks important enough to deserve one;
- not from words that do not point at the file — "ok", "yes", "fine" said in the flow of work, approval of something else (a plan, a diff, a send), or "confirmed" with no file it could be about. An agent reading them as a confirmation is deciding for itself how far an approval reached, which is the exact failure this field exists to expose;
- not by reasoning that the person must have read the file, seen the diff, or approved the work that produced it.

A confirmation in chat is direct and unambiguous when the person's own message confirms the contents of a file they name, or of the file the agent has just asked about by name ("do you confirm the contents of `data/pricing.md`?" — "yes"; "1 - ok" to a numbered question whose item 1 named the file, matched by that item's content), with no doubt which. The agent then runs the tool the command runs, passing the person's words exactly as written, however short — a bare "1 - ok" with no reason is recorded as "1 - ok", never expanded or paraphrased — which the entry records under `chat`, and says in the same reply what it wrote: the file, the actor and the time. The actor is the person the station names, like the report's (`Task Registry` → *Report*).

The ground is that a field an agent can award itself measures precisely what its absence measures, while looking like evidence: `human:alice` written by an agent is indistinguishable from `human:alice` written after Alice confirmed, and the linter checks the field's shape, never its truth. A confirmation in chat keeps the field honest for one reason only — the evidence is a message the person wrote, not the agent's reading of the conversation. The entry carries the words it rests on, and the session transcript lets an audit hold every `human:` entry against the person's message from that moment. That is why the conditions above are strict, and why the entry is written by the tool and never by hand.

When the person says in passing that something is right without naming a file, carry on, or ask in one sentence which file they mean. Do not write the entry.

*Exception path:* any doubt whether the person's words confirm this file — no file named, several files in play, "confirm it" in passing, approval that may have been for something else — resolves to no: write no entry, name the file and ask whether they confirm its contents. No case turns the doubt into an entry.

### Saying the level out loud

An answer resting on an unconfirmed file **says so**, instead of delivering the claim in a
voice indistinguishable from a settled fact. This is not a tag on every sentence. It
applies where the level changes what the reader does next — a dispute, an amount, a
deadline, a commitment to somebody outside, anything about to leave the repository.

Asked what a file contains, just answer: the level changes nothing there and naming it is
noise. Asked to take a position in a dispute on the strength of a file nobody confirmed,
say that it was never confirmed, in the same breath as the position.

**This behaviour, not the field, is the point.** A header that never reaches an answer is
decoration, and the measure of whether this rule works is whether levels start showing up
where they matter — not how many files carry the field.

*Exception path:* an answer resting on files of different levels names the lowest one it
depends on; unsure whether the level changes what the reader does next — name it, because
one clause costs less than a claim promoted to a fact.
