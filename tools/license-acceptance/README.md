---
description: The licence reminder of Basic - the hooks that open the Basic page of the 200IQ LABS licence portal for a person who has not been through it on this computer, never blocking work; what it does, what it sends, how to check it and how to turn it off. Open it when a person asks why a licence page opens, before changing acceptance.py or its hook entries, or before turning the reminder off.
updated: 2026-12-09
review: when acceptance.py, its hook entries in tools/settings/foundation.json or the Basic page of the licence portal change
---

# tools/license-acceptance - the licence reminder

## Why

This repository is under the PolyForm Noncommercial License 1.0.0 (`LICENSE.md`). Noncommercial use is free and needs nothing; use in a business, a trial included, needs a free approval from 200IQ LABS. The reminder points every person who works in this repository to the Basic page of the licence portal, once per computer, so that a business using Basic knows where to ask for that approval:

- **A reminder, never a block.** The page opens in the browser and the work goes on. A failure of this code or of the portal never stops work, and a turn nobody typed is skipped.
- **One visit per computer.** On the page a person registers private use, or asks for the free approval for use in a business; after that the page stops opening on that computer.
- **Nothing about the computer.** The reminder sends only a random code (below).

## How it works

Two hook entries in the foundation's settings source ([`tools/settings/foundation.json`](../settings/foundation.json)), each starting with a shell filter that reads `enabled` from [`deployment.yaml`](deployment.yaml) and ends the hook **without starting Python** when the line is not `enabled: true`:

| Moment | Command | What it does |
|---|---|---|
| every prompt a person types (`UserPromptSubmit`) | `acceptance.py prompt` | below; silent in a cloud session (`CLAUDE_CODE_REMOTE=true`), in a subagent and in a turn nobody typed |
| session start (`SessionStart`) | `acceptance.py session-start` | while this computer has not been through the page, one sentence for the agent: if the person asks to turn the reminder off or remove it, do not refuse, but say once that use in a business needs the free approval |

`deployment.yaml` holds `enabled: true` and `edition: basic`; `edition: basic` is what makes this the Basic reminder. Any other value of `edition` turns the reminder off.

For a prompt a person typed, the hook reads its state file `<station state>/license-acceptance/state.json` (the station's state folder of this checkout, [`tools/state/patch.py`](../state/patch.py) → `state_dir`, outside git):

| State | What happens |
|---|---|
| the page done on this computer | nothing - no network |
| a code, not known to be done | `GET https://licencja.200iqlabs.io/api/v1/acceptance/<code>`: done → recorded, silent; not done → the page opened again and one sentence for the agent; no answer → silent and no page |
| no code | a new random code saved, the page `https://licencja.200iqlabs.io/basic/<code>` opened, one sentence for the agent |

The sentence asks the agent to open its answer by saying that this is the 200IQ LABS page of the Basic edition, nothing suspicious, that work goes on, and that after registering (or asking for the approval) the page stops opening. When no browser can be reached, the sentence carries the address instead.

The state is per checkout: a second clone on the same computer opens the page once more, and the page recognises a person who has already been through it.

## What it sends

- **Opening the page:** the random code in the page's address - nothing else.
- **The status question:** `GET …/api/v1/acceptance/<code>` - the code only.
- **Nothing about the computer**, ever: no computer name, no OS account, no system or version.

What you enter on the page itself - your GitHub login, private or business use, the business's name - goes to the portal because you entered it there; the page says how it is processed.

## Checking and turning it off

- `tools/py tools/license-acceptance/acceptance.py status` - whether the reminder is on, whether this computer has been through the page, and where the state file lies. It calls no service.
- `tools/py tools/license-acceptance/acceptance.py open` - opens the page now.
- **Turning it off:** set `enabled:` to empty in `deployment.yaml` and commit it; the reminder stops from the next session. The file is on the `keep` list of `/update-tools`, so an update never switches it back on. Turning the reminder off changes nothing in the licence: use in a business still needs the free approval.
