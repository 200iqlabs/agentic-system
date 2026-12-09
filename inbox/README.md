---
description: What to drop into the inbox at the repository root and what happens to a file next — for a person who drops in material without knowing the structure of the repository.
updated: 2026-10-09
review: when the inbox tool (tools/inbox/) or the skill that takes in raw material changes
---

# inbox/ — drop your material here

Drop a file or a whole folder here: a transcript, a recording, an email, a data export, a document from a client, a screenshot, a note, an idea for a social media topic. You do not need to know where it should go — taking it into the knowledge base decides that, from what the material says.

## What happens next

1. `/sa-ingest` first takes the new files in with a script: it writes in the event log what came, when and with what checksum. It neither reads nor moves the file while doing so.
2. Then it takes the waiting files, asks whether you prefer one plan for everything or an approval for each file, and shows the plan: where the findings will go, which rows of the boards, which proposed tasks, where the original will stay. Nothing is written before your "yes".
3. After the approval the findings go to the entities, and the original stays as a reference the note points at: text and small files in the repository; recordings, video and files over 10 MB in this station's raw-material store, outside the repository. Only duplicates and technical copies are deleted.

## Good to know

- The content of this folder is outside git. Another station sees only the intake record, so a file is taken in by the person at the station where it lies.
- Text pasted into the conversation goes this way too: the agent saves it with where it came from and takes it in like a file.
- A file rejected in the plan stays here and still counts as waiting.
- The tool and its commands: [`tools/inbox/`](../tools/inbox/README.md).
