---
title: "Describe the company for the system: offer, edge, systems, brand, who decides"
owner: person
start_in_days: 0
group: onboarding
---

## Why

An agent that does not know the company answers in generalities: it does not know what you sell and to whom, how you differ from the nearest alternative, or which system is right when two say different things. Onboarding does not ask about this, so that it ends with what the system cannot work without; you describe the company here, in one conversation with the agent — usually a quarter of an hour.

## What to collect

1. **What you sell and to whom** — in one or two sentences, in your own words.
2. **What sets you apart** from the nearest alternative a client could go to instead of you.
3. **The systems you use** (email, calendar, CRM, drive, accounting…) and **which of them is the source of truth** when two disagree.
4. **The brand from the website** — give only the address of the company's website. The agent reads the typeface, colours and logo from it and records what it found, with the address and the day it read it, or that the website does not give it. The reading can run in the background: the agent hands it to a subagent, and meanwhile you go through the rest. Without a website, point to brand guidelines or logo files; without them, the agent records that the brand is not settled yet. Tone, assets and guidelines beyond the website are a separate task: "Describe the brand more deeply than the website".
5. **Who else will work with the system and who decides what.** Each of these people will go through their own onboarding on their own computer and give their own details; here it is enough to say who they are and what they are responsible for.

## Where to record it

- The agent records points 1–4 in the home the placement table gives the company profile (kind `company-profile`; `tools/py tools/placement/placement.py view` shows the home), with a `description:` header and a date; logo files and guidelines go where the placement table puts brand material.
- Point 5 goes on the team page beside the people registry, outside its generated part. The agent does not create entries for other people in the people registry: each of them does that in their own onboarding.
- What you do not know right away stays empty and becomes a separate task — the agent guesses nothing.

## Done when

- the company profile lies in the home the placement table names and says what you sell and to whom, what sets you apart, which systems you use and which is the source of truth, and what is known about the brand from the website;
- the team page says who else works with the system and who decides what, and each of these people knows their own onboarding is waiting for them.
