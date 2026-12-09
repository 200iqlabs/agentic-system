---
paths:
  - "**/communication/**"
---
# Communication files — the full rules

Moved here from the rules core (`FOUNDATION.md` → *Communication Files*, first stage of the core's budget): the core keeps the rule in short form; this file arrives with a read of any file under a `communication/` folder.

## Communication Files (do NOT read)

`<ENTITY>/communication/` holds the **text of messages exchanged with parties outside the organisation** — chat, email, social. A message between people of the organisation never goes here.
The directory is optional: it does not exist until the entity has correspondence worth
keeping.

The reading rule is the same as for `archive/` and `output/`: **do NOT read unless the
user explicitly asks** — or a `zrodla` link leads to one message (see `Entity Context
Management`). Working in the context of an entity, you do not load these files
— extraction below is what makes that safe. When the user explicitly asks about the
content or history of correspondence, you read and answer.

**Naming:** `YYYY-MM-DD-<channel>-<person>-<slug>.md`.

**Frontmatter:**

```yaml
---
channel: chat | email | social
to: <recipient>          # who received it; for an inbound message, you
from: <sender>           # optional — who sent it; set it on inbound messages
date: YYYY-MM-DD
status: sent | draft | received
extracted: true | false
---
```

**`received` is for messages that arrived, not ones you sent.** The directory holds
correspondence, and a thread is only legible if both halves are in it: an answer whose
question lives nowhere is a quotation without a source. `sent` on a message you did not
send is a plain falsehood in a field whose whole job is to say what happened to it — and
it is not caught by any check, because both values are valid.

`to:` alone cannot carry this. It answers "who has it now", which is true of every message
in the directory; the direction it travelled is a different fact and needs its own field.
Set `from:` on inbound messages so the sender is named, and leave it out on outbound ones,
where it is always you.

*Exception path:* a question the extracted files do not answer and the correspondence
probably does — say so and ask whether to open `communication/`; do not open it to check.
A message whose direction is unclear — forwarded, copied to you, written jointly — is
`received` unless you sent it, with `from:` naming who did; unsure it went out — `draft`.
Unsure whether the other side belongs to the organisation — a person in the people registry does, anyone else is a party outside.

### Extraction is mandatory

What a message settles — decisions, dates, commitments, amounts — goes into the files
that *are* read by default: **changes of state, of who holds the ball and of the next
step into `status.md`** — or into the task, when the next step is ours (rules core →
*Every Open Matter Has a Next Step*) — **durable facts into `data/`**. After extraction,
set `extracted: true`.
A message that settles nothing also gets `extracted: true`, with no entries anywhere.

Without this step, `communication/` becomes an archive nobody reads, and the knowledge
in it never reaches the agent.

*Exception path:* a message that settles something only in part — a tentative date, a
promise with a condition — is extracted as it stands, condition included, never rounded up
to a settled fact. Unsure whether a sentence is a commitment at all — quote it to the user
and ask before setting `extracted: true`.

### The boundary: `deliverables/` vs `communication/` vs `output/`

| Directory | What goes there |
|---|---|
| `deliverables/` | things made **FOR** the recipient — proposals, reports, instructions, in Markdown |
| `communication/` | **the text of messages exchanged with parties outside the organisation** |
| `output/` | sealed generated artefacts — PDFs, scripts, finished outgoing files |

The same artefact never sits in two of the three directories in the table. Example: a proposal sent by email splits
into three files — **the proposal itself** in `deliverables/`, **the PDF** in `output/`,
**the text of the email that carried it** in `communication/`. Which of `data/`, `deliverables/` and `output/` a file of an entity belongs to is one question: the core → *Communication Files*.

*Exception path:* a message that is itself the work — a proposal written straight into the
email body — puts the work in `deliverables/` and keeps in `communication/` the covering
text with a link to it. A file you cannot place in one of the three — ask; a copy in two is
the one answer ruled out.
