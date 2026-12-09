# 200iqlabs/agentic-system

A company's knowledge base in plain files, kept by an AI agent — Claude Code or any tool that reads `AGENTS.md` — with state boards, a task registry and decisions, under rules written in the repository itself.

This is **Basic**, the free version of the system. **Pro**, the complete system, is deployed in companies by 200IQ LABS, who built both (see *Pro and 200IQ LABS* below).

## What is in it

- **The rules core** — `AGENTS.md`, `FOUNDATION.md`, `IDENTITY.md`: how the agent works here and why; rule stores (`rules.yaml`) for rules learned from corrections.
- **The company and its departments** — a folder each, with a state board (`status.md`), a file map, data and decisions; `sa-new-department` creates an empty department.
- **Tasks, decisions, people** — one file per task and per decision, generated boards and index, the day report (`/today`), a typed people registry.
- **The exchange of changes** — committing and synchronising with your team, explained in plain words for people who do not know git.
- **Sessions in the cloud** — a cloud environment for Claude Code on the web, set up with the agent from `tools/cloud-session/README.md` (onboarding offers it), and optional hooks that keep a cloud session on your main branch.
- **Night work** — a plan checked by a script in the evening, results checked in the morning; it starts when you start it.
- **Skill lessons** — skills collect what their overruled runs taught them; you fold lessons into a skill on command.
- **Finding things** — the link graph, the placement table and a repository search.
- **Guidance** — setup, onboarding, a list of what the system can do, "where are we", and `/update-tools`.

## Getting started

You need git, Git LFS, Python 3.10 or newer, and Claude Code.

1. **Create your own private repository from this one** — "Use this template" or an import on GitHub, not a fork: a fork of a public repository stays public, and this repository will hold your company's knowledge.
2. Clone your repository and check that `origin` points at it (`git remote -v`) **before you install the hooks** — the exchange of changes sends your work to `origin`.
3. From the repository root:
   ```bash
   git lfs install
   bash tools/hooks/install.sh
   tools/sync-skills.sh
   ```
4. Open Claude Code in the repository and run `/sa-onboarding`. It talks with you first and sets up this computer along the way (`/setup` is for changing that configuration later). Along the way onboarding writes your first tasks — a two-week path through the system, a few a day; ask "what do I have today?" (or `/today`) to see them.
5. **The licence reminder.** Until someone on a computer has been through the Basic page of the 200IQ LABS licence portal (https://licencja.200iqlabs.io/basic) - registering private use, or asking for the free approval to use Basic in a business - that page opens in their browser when they write to the agent. Work goes on either way; once they have been through it, it stops opening on that computer. The reminder sends only a random code, nothing about the computer (`tools/license-acceptance/README.md`).

## What Basic does not do

Basic is smaller than Pro on purpose. When you ask for one of these, the agent says so in one sentence and helps you do what can be done by hand:

- **Nothing runs on a schedule** — every piece of work starts in a conversation; a night of work is one you plan and start yourself.
- **No automatic quality checks** — nothing checks work automatically before it goes out.
- **No health report** — no regular check of how the system itself is doing, no report of the tokens it used, and no ready package to send when you need help; `/lint` checks the files, `/today` shows the work, and Claude Code's own `/context` and `/cost` show the conversation.
- **No measurements** — no monthly review of how the agent works and no measures of your processes.
- **No specialist agents** — no helpers with a brief of their own; the agent may start helpers for a task you gave it, and you see what they bring back in the conversation.
- **No guided walk through your work** — nothing takes you through open tasks and decisions one by one, and no count under each answer of what waits for you.
- **No handover command** — when a conversation grows long, ask the agent for a handover: it writes one in its answer for you to paste into a new chat.
- **No messages between colleagues** — no messaging or notifications inside the repository; a task you hand to a colleague reaches them in their own `/today` report, and you tell them the rest.
- **No ready-made departments** — you start with empty departments, not prepared sales or marketing ones connected to the systems you keep your records in.
- **No support built in** — help comes from 200IQ LABS by email, not through the system.
- **No data from anyone's work** — lesson banks, the event log and the people registry start empty, and nothing in it comes from a client's work. What stays from where the system was built: each foundation rule carries a counter of how often its signal came back, and some tool descriptions, comments and tests still carry numbers of the builders' own tasks and decisions and the first names of the two people who built it.

## Pro and 200IQ LABS

200IQ LABS built this system. It deploys Pro in companies and does custom work: connecting your own systems, building your processes and agents, setting up your departments. Pro gives you work that goes on while your team is away, with a short report waiting in the morning; mistakes caught before they leave the company; agents that do one kind of work the same way every time; a system that measures itself and gets better each month; departments ready on the first day; and help from the people who built it.

Write to 200IQ LABS at hello@200iqlabs.io, or visit https://200iqlabs.io. Basic sends 200IQ LABS nothing about your computer: its licence reminder sends only a random code to the licence portal, and `/update-tools` and the move to Pro only download a release.

## Moving to Pro

Pro keeps your files where they are: moving to it is an update, not a migration of your work.

1. Write to 200IQ LABS at hello@200iqlabs.io. You accept a licence agreement (in the licence portal, or signed) and get access to the Pro release and its address.
2. Commit your work — the move starts on a clean working tree — and see what the move would do. This writes nothing:
   ```bash
   tools/py tools/template-update/to_full_version.py --source <address of the Pro release>
   ```
3. Move:
   ```bash
   tools/py tools/template-update/to_full_version.py --source <address of the Pro release> --apply
   ```
4. Follow what the move prints at the end, with the agent: the Pro release says what it changed and what is left to you.

After the move this `README.md` and this `LICENSE.md` are gone — replaced by the Pro release's own files, or removed where it has none; from then on the licence agreement you accepted is what binds.

## Languages

The rules core, the main rules file, the skills, the company files you start with and most descriptions of the tools are in English, and the agent answers in the language you write to it. Some parts are still in Polish, the language the system was first built in: the short sentences the agent uses to tell you where your work is (when you do not read Polish, the agent gives such a sentence as it stands and the same in your language right after it), much of what the scripts print (the synchronisation with your team, the rule views, the generated decision index), the files a new department starts with, the descriptions of several tools, the comments and labels of the configuration files, and many tests.

## License

Licensed by 200IQ LABS P.S.A. under the PolyForm Noncommercial License 1.0.0. Without asking, you may use, copy, change and share the software for any noncommercial purpose: personal use with no commercial application (study, research, a hobby project) and use by the noncommercial organisations the licence names (charities, educational and public research institutions, government bodies and the like). Any commercial use, including use in your business and a trial in it, needs a separate licence from the licensor. It is free of charge once approved: request it at https://licencja.200iqlabs.io (contact: hello@200iqlabs.io). It covers work in your own business; deploying Basic for others for money needs a separate approval, on request. The full text is in `LICENSE.md` and is what binds. Code in `tools/_vendor/` is third-party code under its own licenses, which this license does not cover.

Source: https://github.com/200iqlabs/agentic-system.git
